# Cue — coding agent bootstrap

Cue is an offline, headless Linux audio cue appliance. Its purpose is deterministic, manually triggered live audio playback, not a DAW, web application or general-purpose media player.

## Read before planning

Read `docs/agents/README.md` and relevant references, especially `docs/REQUIREMENTS.md` (behavior contract), `docs/ARCHITECTURE.md` and active ADRs. Keep this root file compact; use task-local references. Do not expand scope merely because a tool is available.

## Shared workflow

OpenCode, Claude Code and Copilot are peers. Use relevant skills automatically, not by waiting for user activation. In particular use `git-branch-commit-pr` for repository work, `adr-governance` for durable design decisions, `architectural-residue-records` for actual inherited mismatches, `documentation-and-adrs` for documentation and `test-driven-development` for behavioral changes when those skills are available. If a skill is unavailable, state it and follow the equivalent verifiable workflow. Prefer the user's skill collection over same-named upstream skills. Do not edit shared skills in the container.

- Work in focused branches and reviewable PRs; do not push directly to main. Keep one PR in progress at a time unless the operator directs otherwise.
- Align requirements, code, tests and architecture docs before completion. Document actual decisions, not speculative abstractions.
- Run `python3 -m unittest discover -s tests -v`; use `/usr/bin/python3` in the devcontainer. Report exact tests and environment, including what remains unverified.
- Use `.cue-work/` for ignored local working notes when useful. Do not assume agents share session history or authentication.

## Architecture and safety constraints

- Debian 13, Python, mpv, ALSA; YAML runtime configuration. USB HID/evdev controller, replaceable USB audio interface and USB mass-storage setlist. No runtime networking dependency. Node/npm, agent CLIs, Docker and cloud credentials are development only.
- Keep cue behavior independent of OS, transport, controller identity and audio hardware. Do not hardcode specific devices or fall back silently to another audio device.
- Boot/recovery/reconnection must never start audio. One GO plays one cue. Natural completion arms next; STOP re-arms the same cue; no automatic wrapping. Ignore navigation during playback. Fail visibly without unintended advance.
- Validate/copy a USB setlist before activation; retain last valid cache on failure. No import interrupts playback.
- Keep audio processing external; defer MIDI, custom electronics, web management, database and other speculative scope.
- The container has no physical hardware permissions. Use fake adapters and null audio for automated tests. Validate USB, ALSA, hotplug, cold boot, and systemd on the Dell explicitly. Never claim hardware evidence from a simulated test.
- Never automatically SSH to, deploy to, reboot or enable playback on the appliance without operator action. No automatic authentication or browser login. No secrets, show audio, local device IDs or private network settings in Git.
- Preserve licence and existing user changes. Lifecycle hooks must not mutate tracked files, hide changes or reset the worktree.
