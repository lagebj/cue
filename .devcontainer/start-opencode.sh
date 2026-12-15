#!/usr/bin/env bash
set -Eeuo pipefail
cd "$(git rev-parse --show-toplevel)"
: "${OLLAMA_API_KEY:?Set OLLAMA_API_KEY in the local .env or Codespaces secrets}"
: "${OPENCODE_SERVER_PASSWORD:?Set OPENCODE_SERVER_PASSWORD before starting Web}"
# Suppress browser launch inside the container.
headless=$(mktemp -d "${TMPDIR:-/tmp}/cue-browser.XXXXXX")
printf '#!/bin/sh\nexit 0\n' > "$headless/xdg-open"; chmod +x "$headless/xdg-open"
export PATH="$headless:$PATH"
# Web is development-only. Keep Codespaces port visibility private.
exec opencode web --hostname 0.0.0.0 --port 4096
