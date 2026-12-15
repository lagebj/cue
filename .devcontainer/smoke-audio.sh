#!/usr/bin/env bash
set -Eeuo pipefail
# Decode a generated short WAV without accessing real hardware or producing audible sound.
file=$(mktemp --suffix=.wav); trap 'rm -f "$file"' EXIT
ffmpeg -nostdin -v error -y -f lavfi -i 'sine=frequency=440:duration=0.2' -ar 48000 -ac 2 -c:a pcm_s24le "$file"
mpv --no-config --no-video --ao=null --really-quiet -- "$file"
echo 'Null-output WAV playback smoke test passed (no physical ALSA device tested).'
