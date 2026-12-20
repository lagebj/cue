#!/bin/sh
# Remove the optional display adapter completely:  sudo deployment/display/remove-display.sh [--purge]
# Stops and disables cue-display.service, removes its unit, udev rule and /opt/cue-display, and reloads. Cue itself
# (cue.service, /opt/cue, /etc/cue/config.yaml, /var/lib/cue, the controller rules) is not touched and keeps running.
# --purge also removes the display configuration and the cue-display account and group. Packages (python3-usb, libusb)
# installed earlier are KEPT: they may be in use elsewhere. The tablet is left as it is (adb uninstall local.cue.display).
set -eu
[ "$(id -u)" -eq 0 ] || { echo "run as root (sudo)" >&2; exit 1; }
PREFIX=${CUE_DISPLAY_PREFIX:-/opt/cue-display}
CFG=${CUE_DISPLAY_CONFIG:-/etc/cue/display.yaml}
systemctl disable --now cue-display.service 2>/dev/null || true
rm -f /etc/systemd/system/cue-display.service /etc/udev/rules.d/71-cue-display.rules
rm -rf "$PREFIX" "$PREFIX.new" "$PREFIX.old"
systemctl daemon-reload
udevadm control --reload
udevadm trigger --subsystem-match=usb --action=change
if [ "${1:-}" = "--purge" ]; then
    rm -f "$CFG"
    if id cue-display >/dev/null 2>&1; then userdel cue-display || true; fi
    if getent group cue-display >/dev/null; then groupdel cue-display || true; fi
fi
echo "display adapter removed; cue.service was not touched: $(systemctl is-active cue.service 2>/dev/null || true)"
