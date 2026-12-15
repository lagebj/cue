#!/usr/bin/env bash
set -Eeuo pipefail
mode=${1:---required}
case "$mode" in --required|--best-effort) ;; *) echo 'Use --required or --best-effort' >&2; exit 2;; esac
workspace=$(git rev-parse --show-toplevel)
root="${XDG_DATA_HOME:-$HOME/.local/share}/cue-agent-skills"
config="${XDG_CONFIG_HOME:-$HOME/.config}/opencode"
mkdir -p "$root/repositories" "$config/skills" "$config/instructions" "$workspace/.claude/skills" "$workspace/.agents/skills"
# Personal skills deliberately override upstream names; never overwrite unmanaged files.
roots=("$config/skills" "$workspace/.claude/skills" "$workspace/.agents/skills")
failed=0
sync() {
  local id=$1 url=$2 ref=$3 dir
  dir="$root/repositories/$id"
  if [[ ! -d "$dir/.git" ]]; then
    mkdir -p "$dir"; git -C "$dir" init -q || return 1
    git -C "$dir" remote add origin "$url" || return 1
  fi
  git -C "$dir" remote set-url origin "$url" || return 1
  if git -C "$dir" fetch --quiet --depth 1 origin "$ref" && git -C "$dir" checkout --quiet --detach FETCH_HEAD; then
    printf '[skills] %s at %s\n' "$id" "$(git -C "$dir" rev-parse --short HEAD)"
  elif [[ -d "$dir/skills" ]]; then
    printf '[skills] WARNING: using cached %s\n' "$id" >&2
  else
    printf '[skills] WARNING: unavailable %s\n' "$id" >&2; return 1
  fi
  [[ -d "$dir/skills" ]]
}
sync addy "${ADDY_AGENT_SKILLS_REPOSITORY:-https://github.com/addyosmani/agent-skills.git}" "${ADDY_AGENT_SKILLS_REF:-main}" || failed=1
sync lage "${LAGE_AGENT_SKILLS_REPOSITORY:-https://github.com/lagebj/agent-skills.git}" "${LAGE_AGENT_SKILLS_REF:-main}" || failed=1
if [[ $failed == 1 && $mode == --required ]]; then exit 1; fi
# Remove only links previously managed by this project, including dangling links.
manifest="$root/managed-skills.txt"
if [[ -f "$manifest" ]]; then
  while IFS= read -r name; do
    [[ $name =~ ^[a-z0-9]+(-[a-z0-9]+)*$ ]] || continue
    for dest in "${roots[@]}"; do
      link="$dest/$name"
      if [[ -L "$link" && $(readlink "$link") == "$root/repositories/"* ]]; then rm -- "$link"; fi
    done
  done < "$manifest"
fi
: > "$manifest.next"
for id in addy lage; do
  source_root="$root/repositories/$id/skills"
  [[ -d "$source_root" ]] || continue
  while IFS= read -r -d '' file; do
    dir=$(dirname "$file"); name=$(basename "$dir")
    [[ $name =~ ^[a-z0-9]+(-[a-z0-9]+)*$ ]] || continue
    declared=$(awk 'NR==1 && $0=="---" {f=1;next} f && $0=="---" {exit} f && /^name:[[:space:]]*/ {sub(/^name:[[:space:]]*/, "");print;exit}' "$file" | tr -d "\"'" | tr -d '[:space:]')
    [[ "$declared" == "$name" ]] || { echo "[skills] WARNING: invalid name: $name" >&2; continue; }
    for dest in "${roots[@]}"; do
      link="$dest/$name"
      if [[ -L "$link" && $(readlink "$link") == "$root/repositories/"* ]]; then rm -- "$link"; fi
      if [[ -e "$link" || -L "$link" ]]; then echo "[skills] keeping unmanaged $link" >&2; continue; fi
      ln -s "$dir" "$link"
    done
    printf '%s\n' "$name" >> "$manifest.next"
  done < <(find "$source_root" -mindepth 2 -maxdepth 2 -type f -name SKILL.md -print0 | sort -z)
done
sort -u "$manifest.next" > "$manifest"; rm "$manifest.next"
cat > "$config/instructions/cue-agent-skills.md" <<'INSTRUCTIONS'
# Automatic skill use
Before planning or changing code, inspect available skills and load only relevant skills with the native skill tool. Follow their verification and exit criteria. Prefer the lagebj collection where names overlap. Cue's AGENTS.md and current operator instructions govern project-specific behavior. Do not modify the managed skill repositories.
INSTRUCTIONS
printf '[skills] %s managed names\n' "$(wc -l < "$manifest")"
