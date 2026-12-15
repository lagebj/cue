#!/usr/bin/env bash
set -Eeuo pipefail
file="${XDG_STATE_HOME:-$HOME/.local/state}/cue-devcontainer/opencode.pid"
[[ -s "$file" ]] || exit 0
pid=$(cat "$file")
if [[ "$pid" =~ ^[0-9]+$ ]] && kill -0 "$pid" 2>/dev/null; then
  # Refuse to kill an unrelated process if a stale PID was reused.
  args=$(ps -p "$pid" -o args=)
  [[ "$args" == *opencode* && "$args" == *web* && "$args" == *4096* ]] || { echo 'Stale/unrecognized PID; refusing to kill.' >&2; exit 1; }
  kill "$pid"
fi
rm -f "$file"
