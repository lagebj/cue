#!/usr/bin/env bash
set -Eeuo pipefail
cd "$(git rev-parse --show-toplevel)"
if [[ "${CODESPACES:-false}" != true ]]; then
  marker='# Cue local development environment'
  if ! grep -Fq "$marker" "$HOME/.bashrc" 2>/dev/null; then
    { echo; echo "$marker"; printf 'export CUE_WORKSPACE=%q\n' "$PWD"; echo 'source "$CUE_WORKSPACE/.devcontainer/load-local-env.sh"'; } >> "$HOME/.bashrc"
  fi
fi
bash .devcontainer/sync-agent-skills.sh --required
bash .devcontainer/validate-agent-parity.sh
/usr/bin/python3 -c 'import sys,yaml,evdev; assert sys.version_info[:2] == (3,13); print(sys.version)'
/usr/bin/python3 -m unittest discover -s tests -v
printf 'Development ready. Run opencode, claude, or copilot from the repository root.\n'
