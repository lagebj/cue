#!/bin/sh
# Remove the optional display adapter again. Run as root:  sudo deployment/display/remove-display.sh [--purge]
# Stops and disables cue-display.service, removes its unit and udev rule and reloads. Cue (cue.service, /opt/cue,
# /etc/cue/config.yaml, /var/lib/cue) is not touched and keeps running. --purge also removes /etc/cue/display.yaml and
# the cue-display account and group. The phone is left as it is (uninstall the app with adb if wanted).
set -eu
[ "$(id -u)" -eq 0 ] || { echo "run as root (sudo)" >&2; exit 1; }
systemctl disable --now cue-display.service 2>/dev/null || true
rm -f /etc/systemd/system/cue-display.service /etc/udev/rules.d/71-cue-display.rules
systemctl daemon-reload
udevadm control --reload
udevadm trigger --subsystem-match=usb --action=change
if [ "${1:-}" = "--purge" ]; then
    rm -f /etc/cue/display.yaml
    id cue-display >/dev/null 2>&1 && userdel cue-display || true
    getent group cue-display >/dev/null && groupdel cue-display || true
fi
echo "display adapter removed; cue.service was not touched: $(systemctl is-active cue.service 2>/dev/null || true)"
