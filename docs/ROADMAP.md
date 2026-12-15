# Roadmap

1. Foundation: agreed architecture, requirements, state model and tests.
2. First vertical slice (M1; software implemented, audible ALSA output on the OptiPlex confirmed by the owner, remaining acceptance steps tracked in `docs/ACCEPTANCE.md`): explicit local directory, terminal commands via SSH, mpv/ALSA adapter, explicit audio device, real WAV playback. Validate stop/end/error semantics and startup silence on Dell.
3. USB import (M2; software implemented, physical acceptance pending per `docs/ACCEPTANCE.md`): transactional bounded cache, validated audio, read-only removable media discovery, idle-only activation and fault injection.
4. HID: evdev selection and mapping, repeat suppression, reconnect handling; ordinary keyboard test then real pedal.
5. Appliance lifecycle: unprivileged systemd service, provisioning and diagnostics, cold boot and offline tests, local recovery instructions.
6. Stage qualification: extended USB cable, feedback/display, audio interface selection, level and noise checks, effects bypass, rack integration and rehearsal stress testing.

Do not purchase hardware to complete milestones 1–2. Do not declare stage-ready until hardware and failure tests pass.
