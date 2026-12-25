# Cue — coding agent bootstrap

Cue is an offline, headless Linux audio cue appliance. Its purpose is deterministic, manually triggered live audio playback, not a DAW, web application or general-purpose media player.

## Read before planning

Read `docs/agents/README.md` and relevant references, especially `docs/REQUIREMENTS.md` (behavior contract), `docs/ARCHITECTURE.md` and accepted ADRs. For V2 work also read `docs/specs/README.md`, the relevant part of the V2 specification and the planned scenarios in `features/v2/`. Keep this root file compact; use task-local references. Do not expand scope merely because a tool is available.

## Shared workflow

OpenCode, Claude Code and Copilot are peers. Use relevant skills automatically, not by waiting for user activation. In particular use `git-branch-commit-pr` for repository work, `adr-governance` for durable design decisions, `architectural-residue-records` for actual inherited mismatches, `documentation-and-adrs` for documentation and `test-driven-development` for behavioral changes when those skills are available. If a skill is unavailable, state it and follow the equivalent verifiable workflow. Prefer the user's skill collection over same-named upstream skills. Do not edit shared skills in the container.

- Work in focused branches and reviewable PRs; do not push directly to main. Keep one PR in progress at a time unless the operator directs otherwise.
- **V2 DEVELOPMENT IS AUTHORISED (owner decision, 2026-12-25; the earlier implementation hold is lifted, history in `docs/ROADMAP.md`).** Authorisation to develop is not acceptance of an ADR, not hardware qualification, not operational readiness and not concert readiness; it does not mark any unperformed physical test as passed. Work one milestone and one reviewed PR at a time, in the order of the dependency model (first milestone: V1, domain model and operational contracts). Follow the V1 protection guardrails in `docs/ROADMAP.md` (USB-only workflow, YAML, cache, HID semantics, offline, display failure never interrupts playback, no V2 dependency of ordinary playback). Do not create releases, tags or deployments, and do not touch the appliance, unless the owner directs it. Never edit the authorisation record in `docs/ROADMAP.md` yourself; the V1 baseline tag `v1-baseline-2026-12-25` must never be moved or deleted. See `docs/ROADMAP.md` and `docs/RELEASE-AND-RECOVERY.md`.
- For V2 work: the specification and V2 ADRs (`docs/V2-DECISIONS.md`) authorise behaviour only once an ADR is Accepted by the owner (development being authorised does not accept any Proposed ADR). Start from an Accepted ADR and planned scenarios; if neither exists, obtain the decision first. Do not choose the audio engine, synthesis engine, plugin hosting, panning/stereo algorithms, ML runtime, phone OS/transport or database without the investigation and ADR. Planned, proposed or hardware scenarios are never passing tests. Contract decisions never wait for hardware; physical qualification is separate evidence. Follow the scenario lifecycle in `docs/specs/README.md`.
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
