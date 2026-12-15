#!/usr/bin/env bash
# Generate a small synthetic setlist (sine tones, no copyrighted audio) for development
# or acceptance testing. Usage: scripts/make-dev-setlist.sh DIR [SECONDS_PER_CUE]
set -Eeuo pipefail
dir=${1:?usage: $0 DIR [seconds]}; secs=${2:-4}
mkdir -p -- "$dir"
i=0
for name in 01_Intro 02_Transition 03_Outro; do
  i=$((i+1))
  ffmpeg -nostdin -v error -y -f lavfi -i "sine=frequency=$((220*i)):duration=$secs" -ar 48000 -ac 2 -c:a pcm_s24le -- "$dir/$name.wav"
done
echo "Wrote 3 cues to $dir"
