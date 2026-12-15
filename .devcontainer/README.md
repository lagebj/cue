# Cue development container

Adapted from [Matchboard's development setup](https://github.com/lagebj/matchboard/tree/main/.devcontainer). Debian 13 (`node:24-trixie`) provides distro Python 3.13, YAML and evdev. Node 24/npm exist only for agent tooling. No application database, frontend, Docker-in-Docker or privileged USB passthrough.

## Open from VS Code on macOS

1. Install/start Docker Desktop (or compatible Docker engine) and VS Code's Dev Containers extension.
2. Open the Cue repository folder. Ensure `.env` is ignored (`git check-ignore .env`) **before** adding secrets. If it is not ignored, add `.env` to the repository's `.gitignore`.
3. Copy `.env.example` to `.env`, set the credentials you actually use. The file is sourced as trusted shell code for interactive local shells; do not put untrusted content in it. Codespaces uses injected secrets instead.
4. Run **Dev Containers: Reopen in Container**. The create hook installs skills, checks agent parity and runs the existing unit tests. Local startup refreshes skills but does not launch a web server.
5. In the container terminal: `opencode`, `claude`, or `copilot`. Authenticate interactively if necessary. None of the hooks authenticates automatically.

## Agents

- OpenCode `1.18.8`, same Ollama Cloud GLM-5.1 configuration as Matchboard; set `OLLAMA_API_KEY`. The model and version are carried over, not independently tested against the provider.
- Claude Code via Anthropic's feature; subscription-only managed settings and a Cue-specific named volume. Optional `CLAUDE_CODE_OAUTH_TOKEN` supplied through a secret or trusted local `.env`, never committed. Use `claude` to log in if required.
- GitHub Copilot CLI via npm, currently `latest` as in Matchboard, and `gh` feature. Use normal interactive auth or supported secret env variables. Copilot bootstrap points to canonical `AGENTS.md`; actual skill discovery depends on the agent version.
- Shared skill sources: `addyosmani/agent-skills` and `lagebj/agent-skills`, personal collection wins collisions. Default refs are `main`, overridable by branch/tag/commit using `ADDY_AGENT_SKILLS_REF` and `LAGE_AGENT_SKILLS_REF`. Optional repository overrides `ADDY_AGENT_SKILLS_REPOSITORY` / `LAGE_AGENT_SKILLS_REPOSITORY`.
- Canonical cache: `~/.local/share/cue-agent-skills/repositories/`. Links in OpenCode's global skills directory, `.claude/skills/` and `.agents/skills/` point to the same files; generated project links are ignored. First creation requires sources (or cached copies), restart refresh is best-effort. Review upstream changes and pin refs for reproducibility when appropriate.
- Claude config persists across rebuilds; other agent authentication/session caches may not. No shared conversation state. `.cue-work/` is ignored workspace scratch space.

```bash
bash .devcontainer/sync-agent-skills.sh --required
bash .devcontainer/validate-agent-parity.sh
```

Validation checks files, installed CLI commands and shared skill paths; it does not prove the agents actually load every instruction or authenticate. Inspect each agent's context/skill discovery manually after login.

## Verification

```bash
/usr/bin/python3 --version
/usr/bin/python3 -m unittest discover -s tests -v
bash .devcontainer/smoke-audio.sh
```

The smoke test generates a short WAV, decodes it through mpv with `--ao=null`, then removes it. It cannot verify physical sound output. The application includes M1 playback (mpv, null output in the container) and the M2 USB import/cache pipeline, which in the container runs only against simulated sources (`source_mode: simulated_usb`, `examples/config.dev-usb-sim.yaml`; the tests use fake devices and fake mount runners, and `lsblk` sees no USB hardware). The M3 HID controller adapter (`cue/hid.py`) is exercised only with simulated evdev devices (no `/dev/input` access, `/dev/uinput` or USB passthrough); real devices are tested on the Dell. Python dependencies are Debian packages (`python3-yaml`, `python3-evdev`) to match target provisioning; no pip into externally managed system Python. No systemd daemon, real USB devices, `/dev/snd`, host Docker socket or privileged mode required. Real hardware tests and service deployment are explicit operator actions on the Dell, using Git and SSH. Never use the Dell for automatic lifecycle checks.

## Codespaces (optional)

Use the same configuration. Add repository-scoped `OLLAMA_API_KEY` and `OPENCODE_SERVER_PASSWORD` as secrets for automatic OpenCode Web startup, keep forwarded port 4096 **Private**. `OPENCODE_SERVER_USERNAME` is nonsecret. Optional `CLAUDE_CODE_OAUTH_TOKEN` can reduce repeated authentication. `post-start.sh` starts Web only in Codespaces and only with both required secrets. Local users can explicitly run `bash .devcontainer/start-opencode.sh` if desired; set the password and keep the port private. Never expose it publicly. Stop a lifecycle-started process with `bash .devcontainer/stop-opencode.sh`. Logs: `~/.local/state/cue-devcontainer/opencode.log`.

## Scope and limitations

No Matchboard-specific Postgres, Neon, Vercel, Brevo, Next.js, OPA or Swamp tooling. No physical-device testing, automatic deployment or production service management. All development-agent tooling is separate from deployment/bootstrap.sh. Agent versions mirror the inspected Matchboard setup; image tags, feature releases, skill refs and `latest` Copilot are not fully immutable, so this is repeatable configuration rather than a bit-for-bit locked image. The initial Docker image build and authenticated agent tests still need to be run on a Docker-capable machine.
