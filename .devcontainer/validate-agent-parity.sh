#!/usr/bin/env bash
set -Eeuo pipefail
cd "$(git rev-parse --show-toplevel)"
for tool in opencode claude copilot gh; do command -v "$tool" >/dev/null || { echo "Missing $tool" >&2; exit 1; }; done
[[ $(wc -c < AGENTS.md) -le 12288 ]]
grep -Fxq '@AGENTS.md' CLAUDE.md
test -f .github/copilot-instructions.md
test -f docs/agents/README.md
jq -e '.forceLoginMethod == "claudeai" and .env.ANTHROPIC_API_KEY == ""' .devcontainer/managed-settings.json >/dev/null
cmp .devcontainer/managed-settings.json /etc/claude-code/managed-settings.json
root="${XDG_DATA_HOME:-$HOME/.local/share}/cue-agent-skills"
config="${XDG_CONFIG_HOME:-$HOME/.config}/opencode"
manifest="$root/managed-skills.txt"
test -s "$manifest"
while IFS= read -r name; do
  canonical=$(realpath -e "$config/skills/$name/SKILL.md")
  [[ "$canonical" == "$root/repositories/"* ]]
  [[ $(realpath -e ".claude/skills/$name/SKILL.md") == "$canonical" ]]
  [[ $(realpath -e ".agents/skills/$name/SKILL.md") == "$canonical" ]]
done < "$manifest"
printf 'Agent parity: CLI presence, instruction files and %s shared skill paths verified.\n' "$(wc -l < "$manifest")"
