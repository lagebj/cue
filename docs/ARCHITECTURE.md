# Architecture

## Context and decisions

Cue is a dedicated stage appliance, not a DAW or network service. The initial target is an existing Dell OptiPlex 9020 USFF with SSD, Debian 13 and USB Wi-Fi for SSH maintenance only. The target has approximately 16 GB RAM and a **128 GB SSD** (not 256 GB); verify with `df` on the unit, because the cache budget and free-space reserve are sized for it. No hardware model is a software dependency.

USB mass storage -> transactional local setlist cache -> cue engine -> mpv -> ALSA -> replaceable USB audio interface -> external analogue processing/bypass -> FOH or recording rig.

USB HID pedal -> evdev adapter -> cue commands -> cue engine. Operational state is published read-only to a volatile status file (M5, ADR 0015, `docs/DISPLAY.md`) that the terminal dashboard and a future independent USB display read. Olympus RS31H or equivalent is a reference, not a requirement. Exact HID mappings and cable length remain unverified (M3 implements the adapter; see `docs/CONTROLLER.md`).

## V2 direction

Proposed (not accepted, not implemented): [V2 specification](specs/creative-performance-appliance.md) and the Proposed V2 ADRs ([register](V2-DECISIONS.md)). The sections below describe the shipped appliance. **V1 foundations (Accepted ADR 0016, 0017, 0018, 0034):** `cue/modes.py` (pure mode, admission and control-epoch mechanism owned by `CueApp`; PERFORMANCE only) and `cue/domain/` (immutable logical model, manifest, legacy USB adapter, profile contracts and a simulated prepared-cue state contract), documented in [DOMAIN-MODEL](DOMAIN-MODEL.md). `cue/domain` is imported by no runtime module and the playback path is unchanged.

## Boundaries

M5 adds (`cue/`): `contract.py` (pure projection of a `Snapshot` into the versioned, bounded JSON contract) · `publisher.py` (`StatusPublisher`: one thread, bounded lock wait, atomic single-file replacement, bounded failure logging; ADR 0015) · `presentation.py` (stdlib-only decoding, freshness and readiness shared by consumers) · `status_view.py` (read-only terminal dashboard). `CueApp` gains `try_snapshot(timeout)`, `Snapshot.previous_filename` and `Snapshot.import_outcome` (`status.ImportOutcome`); `config.StatusConfig` adds the optional `status` section; the unit's runtime directory is 0755. The display is outside Cue Core: `Cue Core -> status.json -> independent USB display adapter -> display device`.

M8 (PR 12, ADR 0030) adds the optional display path, entirely outside the core: `cue/display/` (`protocol.py` bounded CRC-checked frames, `aoa.py` Android Open Accessory negotiation and the PyUSB implementation behind a small fake-able interface, `adapter.py` the sampling and delivery loop built on `cue.presentation`, `config.py` its own `display.yaml`, `replay.py` a fixture publisher for bring-up), `deployment/display/` (an isolated root-owned `/opt/cue-display` tree and `python3 -I` launcher, optional unit, generated port-pinned udev rule, installer and remover; installed beside the running Cue without replacing `/opt/cue`; nothing enabled by default) and `android/` (native API 21 app whose logic is a parity-tested counterpart of `cue.presentation`). Cue Core imports none of it and works identically without it; the display receives the published bytes only, over USB host to display, and nothing flows back. Physically unqualified; see `docs/DISPLAY.md` and `docs/DISPLAY-HARDWARE-VALIDATION.md`. **Management device (owner decision 2026-12-25):** the ASUS ZenPad P01Z (Android 5.0.2, API 21, x86) is the intended management device, including for V2; it is the current target and not a dependency of Cue Core, which stays independent of OS, transport and device identity. API 21 and x86 compatibility are requirements of the initial V2 management application, and the native Android application and the AOA link above are its starting point ([ROADMAP](ROADMAP.md)).

M4 adds (`cue/`): `audio.py` (USB audio discovery by stable card id, `AudioResolver` GO gate, `AudioMonitor` interface-loss polling; ADR 0013) · `diagnose.py` (read-only `--diagnose` summary) · headless mode in `__main__.py` and `deployment/` (installer, systemd unit, udev/polkit/logind; ADR 0014).

M2 adds (`cue/`): `cache.py` (bounded transactional store: committed state, generations, reclamation, recovery; ADR 0006/0007) · `importer.py` (staged copy, fingerprint, verification, validation, activation hand-off) · `usb.py` (lsblk eligibility, udisks read-only mount, simulated directory source; ADR 0004/0005) · `ingest.py` (source events -> serialised import -> automatic idle-time activation; ADR 0008) · `status.py`. Import and cue state are separate; `CueApp.activate_setlist` is the only activation point. Source modes: `directory` (M1, play in place), `simulated_usb` (a directory fed through the real import pipeline) and `usb`. M1 implementation map (`cue/`): `state.py` (authoritative engine) · `setlist.py` (discovery/ordering) · `validate.py` (ffprobe + ffmpeg decode) · `loader.py` (candidate pipeline) · `config.py` · `playback.py` (mpv adapter, ADR 0001) · `app.py` (serialising command/event boundary and state snapshots) · `terminal.py` + `__main__.py` (operator input). Controllers call `CueApp.execute()` and read `CueApp.snapshot()`; the HID adapter uses the same calls. M4 adds `audio.py` (USB interface discovery, resolver, monitor; ADR 0013), `--headless` and `deployment/` (systemd unit, installer; ADR 0014).

Threading: operator thread and one thread per playback session; `CueApp` serialises everything on one lock. Adapters never hold that lock while joining threads.

- Pure cue state model: serializes commands and accepts playback completion/failure notifications; owns cue identity and ordering.
- Playback adapter: mpv (JSON IPC, one process per session; see ADR 0001) with an explicit ALSA target (configured, or `auto_usb`: the sole USB interface resolved by card id, ADR 0013); no automatic fallback or automatic playback. Confirm playback starts and ends, correlate events to playback generation, and stop safely on shutdown.
- Import adapter (M2): discovers eligible removable filesystems (ADR 0004) by polling `lsblk`, mounts them read-only through udisks2 without elevating Cue (ADR 0005), reads the root with the M1 discovery code, fingerprints, checks the storage budget, stages a copy, verifies it, validates the staged audio with ffmpeg, and activates only when idle through the single activation point (ADR 0006-0008). It never writes to or executes anything from the source, never imports a boot/system or cache disk, and imports nothing when several removable filesystems are present. A failed import retains the last valid set.
- HID adapter (M3, `cue/hid.py`, ADR 0009-0012): one worker thread polls sysfs for a device matching the configured USB vendor/product (optional name/serial), opens only matches that expose all mapped `EV_KEY` codes, takes an exclusive grab, discards queued events and snapshots held keys, then maps press edges to the allowlisted commands `GO STOP NEXT PREVIOUS` through `CueApp.execute()` (allowlist incl. `RESET`; optional long-press gesture between navigation commands, ADR 0010). Held keys at connect/reconnect/`SYN_DROPPED` stay unarmed until released. Disconnect releases the device and reports `ControllerStatus` (separate from cue state) without touching playback. Unprivileged access through a vendor/product-scoped udev rule and group (`deployment/udev/`). `cue/hid_diag.py` is a read-only diagnostic (`list`, `watch`) that never creates the application. Only `EV_KEY` is supported; no debounce, gestures or HID report parsing. Not yet verified on hardware.
- Configuration: YAML (default location on the appliance /etc/cue/config.yaml; M1 takes `--config PATH`), PyYAML safe_load plus explicit schema validation that rejects unknown keys. Cache under /var/lib/cue/setlists (`cache.directory`; development uses a temporary directory). No database. Runtime state in memory. No credentials or audio assets in Git.
- Deployment: dedicated unprivileged service account, systemd, journal diagnostics, reproducible provisioning. Privileged mounting handled separately with least privilege. No desktop, HTTP server, network API or custom firmware required.

## Audio and physical design

Prefer class-compliant USB audio with balanced stereo outputs and optional additional channels. Select model only after validating Linux routing and startup. External effects remain outside software; use appropriate line/instrument level adaptation, physical bypass and isolation where necessary. Dry/wet recording is future expansion. Rack format preferred; dimensions, cooling, power and mounting not yet finalized.

## Safety invariants

Boot/restart never plays; natural completion arms next cue without playing; final cue completes the set without wrapping. STOP re-arms the current cue. NEXT/PREVIOUS ignored during playback. Playback errors never count as natural completion. Reconnection never triggers playback. Explicitly selected missing audio device inhibits playback. Controller disconnect does not interrupt an already playing cue. Hardware/driver failure handling must be tested on target.


## Operational status (M5)

**Worker**: one daemon thread does all status I/O; lifecycle calls set a flag and wake it (they never wait on it), `stop()` joins with a bound and a stalled worker is abandoned. The start-up preflight (`publisher.preflight`: volatility, destination and `.tmp` inspection) also runs on the worker; non-volatile or foreign targets disable publication and nothing is written before it succeeds. **Flow**: `CueApp.try_snapshot` (the only moment the application lock is taken, 0.5 s bound) -> `contract.message` (projection, truncation, ASCII JSON, 32 KiB bound; no lock) -> `/run/cue/status.json.tmp` -> `rename` over `status.json` (no lock). Four publications a second; the heartbeat is the publication itself. If the lock cannot be taken nothing is written. The lifecycle (`initialising`, `operational`, `shutting_down`) is set by `__main__` and is independent of the engine states. Consumers (`presentation.StatusLink`) read the file, never write it.

**Failure domains**: the publisher thread, the filesystem and every consumer are outside the playback path; no failure in them raises into `CueApp`. Persistent state (`/var/lib/cue`) and volatile status (`/run/cue`) are separate directories with separate systemd lifecycles.

**Diagnostics** reach the contract only through `contract.py` summaries and a path guard; originals stay in the journal. **Known limits**: the file is at most about 2 s behind a crash; progress is an estimate; a restart forgets the last import outcome; `XDG_RUNTIME_DIR` doubles as the status directory by default; the physical display path (M8) is implemented in software only and unqualified on hardware.

## USB import and cache (M2)

**Flow**: USB mass storage -> `lsblk` discovery -> read-only mount (`udisksctl`, `ro,nosuid,nodev,noexec`) -> M1 root discovery/ordering -> SHA-256 fingerprint -> duplicate/budget checks -> staging copy -> verification -> ffmpeg validation of the staged copy -> (idle) atomic commit -> cleanup. All playback paths point into the committed cache, so the stick can be removed once the import is `activated` or `pending`.

**Privileges**: Cue runs unprivileged. Only the mount action is delegated (polkit example in `deployment/polkit/`). Runtime packages: `python3 python3-yaml mpv ffmpeg util-linux udisks2` (devcontainer and `deployment/bootstrap.sh` already install them; there is no new Python dependency).

**Filesystems**: FAT32 (`vfat`) and exFAT by default (Debian 13 kernel drivers). NTFS may be enabled with `usb.filesystems` but is unverified; failures are reported, not worked around. Unsupported or unreadable filesystems are reported and skipped.

**Storage**: bounded by `cache.*` (defaults 20 GiB total, 8 GiB per setlist, 15 GiB free reserve, one previous generation). Nothing is preallocated and no routine manual cleanup is expected. Details, reclamation order and limits: ADR 0007. Transaction boundaries and recovery table: ADR 0006.

**Logging**: structured events on stderr only (journald-friendly); no application-managed log files.

**Known limits**: discovery latency is up to one poll interval; the free-space reserve is checked, not guaranteed against other writers; default startup integrity checks use sizes (not content); udisks/polkit/hotplug behaviour is verified only on the appliance.
