#!/usr/bin/env bash
# Source only a user-owned, trusted shell-compatible .env file. No values are logged.
[[ "${CODESPACES:-false}" != true ]] || return 0
workspace="${CUE_WORKSPACE:-$(git rev-parse --show-toplevel 2>/dev/null || true)}"
[[ -n "$workspace" && -f "$workspace/.env" ]] || return 0
# Do not change the calling shell's allexport setting.
case $- in *a*) source "$workspace/.env" ;; *) set -a; source "$workspace/.env"; set +a ;; esac
