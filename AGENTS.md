# Cue — coding agent bootstrap

Cue is an offline, headless Linux audio cue appliance. Its purpose is deterministic, manually triggered live audio playback, not a DAW, web application or general-purpose media player.

## Read before planning

Read `docs/agents/README.md` and relevant references, especially `docs/REQUIREMENTS.md` (behavior contract), `docs/ARCHITECTURE.md` and accepted ADRs. For V2 work also read `docs/specs/README.md`, the relevant part of the V2 specification and the planned scenarios in `features/v2/`. Keep this root file compact; use task-local references. Do not expand scope merely because a tool is available.

## Shared workflow

OpenCode, Claude Code and Copilot are peers. Use relevant skills automatically, not by waiting for user activation. In particular use `git-branch-commit-pr` for repository work, `adr-governance` for durable design decisions, `architectural-residue-records` for actual inherited mismatches, `documentation-and-adrs` for documentation and `test-driven-development` for behavioral changes when those skills are available. If a skill is unavailable, state it and follow the equivalent verifiable workflow. Prefer the user's skill collection over same-named upstream skills. Do not edit shared skills in the container.

- Work in focused branches and reviewable PRs; do not push directly to main. Keep one PR in progress at a time unless the operator directs otherwise.
- **V2 IMPLEMENTATION HOLD (owner decision, in force):** do not implement, prototype, benchmark or investigate V2, add V2 dependencies, schemas or tests of V2 behaviour, promote V2 scenarios to implemented, or create releases, tags or deployments, until the owner explicitly lifts the hold in `docs/ROADMAP.md` (first condition: the management device, the ASUS ZenPad P01Z per the owner decision of 2026-12-25, is qualified for its V1 display role). Accepted V2 ADRs record decisions; they do **not** authorise implementation. Never edit the hold status yourself. Current work is the remaining V1 appliance qualification and any V1 fix the owner directs. See `docs/ROADMAP.md` and `docs/RELEASE-AND-RECOVERY.md`.
- For V2 planning (documentation only while the hold lasts): the specification and V2 ADRs (`docs/V2-DECISIONS.md`) authorise behaviour only once an ADR is Accepted by the owner and the hold is lifted. Start from an Accepted ADR and planned scenarios; if neither exists, obtain the decision first. Do not choose the audio engine, synthesis engine, plugin hosting, panning/stereo algorithms, ML runtime, phone OS/transport or database without the investigation and ADR. Planned, proposed or hardware scenarios are never passing tests. Contract decisions never wait for hardware; physical qualification is separate evidence. Follow the scenario lifecycle in `docs/specs/README.md`.
- Establish behavioural scenarios before implementation and use test-driven development for behaviour changes. Keep PRs small and independently reviewable; preserve existing USB-only behaviour. Creative, AI, capture and analysis work stays isolated from Performance Mode; performance is deterministic and plays approved bytes only. Storage limits are architectural requirements. Avoid new frameworks and runtime dependencies without an ADR.
- Align requirements, code, tests and architecture docs before completion. Document actual decisions, not speculative abstractions.
- Run `python3 -m unittest discover -s tests -v`; use `/usr/bin/python3` in the devcontainer. Report exact tests and environment, including what remains unverified.
- Use `.cue-work/` for ignored local working notes when useful. Do not assume agents share session history or authentication.

## Architecture and safety constraints

- Debian 13, Python, mpv, ALSA; YAML runtime configuration. USB HID/evdev controller, replaceable USB audio interface and USB mass-storage setlist. No runtime networking dependency. Node/npm, agent CLIs, Docker and cloud credentials are development only.
- Keep cue behavior independent of OS, transport, controller identity and audio hardware. Do not hardcode specific devices or fall back silently to another audio device.
- Boot/recovery/reconnection must never start audio. One GO plays one cue. Natural completion arms next; STOP re-arms the same cue; no automatic wrapping. Ignore navigation during playback. Fail visibly without unintended advance.
- Validate/copy a USB setlist before activation; retain last valid cache on failure. No import interrupts playback.
- V1 keeps audio processing external; creative generation, effects and spatial rendering exist only as V2 proposals and are not enabled by the current runtime. Defer MIDI, custom electronics, web management, database and other speculative scope.
- The container has no physical hardware permissions. Use fake adapters and null audio for automated tests. Validate USB, ALSA, hotplug, cold boot, and systemd on the Dell explicitly. Never claim hardware evidence from a simulated test.
- Never automatically SSH to, deploy to, reboot or enable playback on the appliance without operator action. No automatic authentication or browser login. No secrets, show audio, local device IDs or private network settings in Git.
- Preserve licence and existing user changes. Lifecycle hooks must not mutate tracked files, hide changes or reset the worktree.
