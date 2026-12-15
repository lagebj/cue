#!/usr/bin/env bash
set -Eeuo pipefail
cd "$(git rev-parse --show-toplevel)"
bash .devcontainer/sync-agent-skills.sh --best-effort
if [[ "${CODESPACES:-false}" != true ]]; then
  echo 'Local devcontainer: use opencode, claude or copilot in the terminal.'; exit 0
fi
if [[ -z "${OLLAMA_API_KEY:-}" || -z "${OPENCODE_SERVER_PASSWORD:-}" ]]; then
  echo 'OpenCode Web not started: both Codespaces secrets are required.'; exit 0
fi
state="${XDG_STATE_HOME:-$HOME/.local/state}/cue-devcontainer"
mkdir -p "$state"
if [[ -s "$state/opencode.pid" ]] && kill -0 "$(cat "$state/opencode.pid")" 2>/dev/null; then
  echo 'OpenCode Web process already running; check the private forwarded port.'; exit 0
fi
if lsof -nP -iTCP:4096 -sTCP:LISTEN >/dev/null 2>&1; then echo 'Port 4096 already in use; no second server started.'; exit 0; fi
nohup bash .devcontainer/start-opencode.sh > "$state/opencode.log" 2>&1 </dev/null &
echo $! > "$state/opencode.pid"
for _ in {1..30}; do
  pid=$(cat "$state/opencode.pid")
  if ! kill -0 "$pid" 2>/dev/null; then echo "OpenCode exited; inspect $state/opencode.log" >&2; rm -f "$state/opencode.pid"; exit 1; fi
  if lsof -nP -iTCP:4096 -sTCP:LISTEN >/dev/null 2>&1; then echo 'OpenCode Web listening on private port 4096.'; exit 0; fi
  sleep 1
done
echo "OpenCode Web did not listen within 30 seconds; inspect $state/opencode.log" >&2
exit 1
