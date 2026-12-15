#!/bin/sh
# Development dependencies only. Does not configure networking or enable playback.
set -eu
sudo apt update
sudo apt install -y git python3 python3-venv python3-yaml python3-evdev mpv ffmpeg alsa-utils udisks2 evtest usbutils
