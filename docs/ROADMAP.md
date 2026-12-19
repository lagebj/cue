# Roadmap

1. Foundation: agreed architecture, requirements, state model and tests.
2. First vertical slice (M1; software implemented, audible ALSA output on the OptiPlex confirmed by the owner, remaining acceptance steps tracked in `docs/ACCEPTANCE.md`): explicit local directory, terminal commands via SSH, mpv/ALSA adapter, explicit audio device, real WAV playback. Validate stop/end/error semantics and startup silence on Dell.
3. USB import (M2; software implemented, physical acceptance pending per `docs/ACCEPTANCE.md`): transactional bounded cache, validated audio, read-only removable media discovery, idle-only activation and fault injection.
4. HID (M3; software implemented, physical acceptance pending per `docs/ACCEPTANCE.md`): evdev selection by configured identity, press-edge mapping to GO/STOP/NEXT/PREVIOUS, repeat/held-button suppression, reconnect and resynchronisation safety, narrow udev permissions; spare-keyboard test then real pedal. Rehearsal navigation (RESET, PREVIOUS from COMPLETE), automatic idle-time setlist activation and an optional long-press RESET gesture remove the need for a terminal in normal operation.
5. Appliance lifecycle (M4; software implemented, physical acceptance per `docs/ACCEPTANCE.md`): headless mode, unprivileged systemd service, installer, automatic USB audio interface selection, power-button shutdown, offline operation, diagnostics and `docs/QUICKSTART.md`.
6. Operational status (M5; software implemented, physical acceptance per `docs/ACCEPTANCE.md`): versioned read-only status file in `/run/cue`, terminal reference dashboard, readiness and freshness model, visible failed imports, fixtures and `docs/DISPLAY.md` for a future USB display (ADR 0015). No display hardware or transport is part of M5.
7. Physical display integration (not started): an independent USB adapter (Android Open Accessory with a Galaxy S10, or a USB-serial display), Android or firmware application and mounting.
8. Stage qualification: extended USB cable, feedback/display, level and noise checks, effects bypass, rack integration and rehearsal stress testing.

Do not purchase hardware to complete milestones 1–2. Do not declare stage-ready until hardware and failure tests pass.
