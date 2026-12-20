#!/bin/sh
# Remove the optional display adapter completely:  sudo deployment/display/remove-display.sh [--purge]
# Stops and disables cue-display.service, removes its unit, its udev rule and /opt/cue-display, and reloads systemd and
# udev rules. Cue itself (cue.service, /opt/cue, /etc/cue/config.yaml, /var/lib/cue, the controller rules) is never
# touched. --purge also removes /etc/cue/display.yaml and the cue-display account and group. Packages installed earlier
# (python3-usb, libusb) are KEPT. Paths are fixed (paths.sh). /opt/cue-display is deleted ONLY if it is a real directory
# carrying the marker the installer wrote; anything else is left alone and the script stops before changing anything.
# No USB device is triggered or reset: a tablet that is already connected keeps its device node permissions until it is
# unplugged and replugged; the removed rule no longer applies to any later enumeration.
set -eu
SRC=$(cd "$(dirname "$0")/../.." && pwd)
. "$SRC/deployment/display/paths.sh"
[ "$TEST" = 1 ] || [ "$(id -u)" -eq 0 ] || { echo "run as root (sudo)" >&2; exit 1; }
check_tree "$PREFIX" || { echo "$PREFIX (or .new/.old) exists but was not created by the display installer (no $MARKER, or a symlink). Nothing was removed." >&2; exit 1; }
PURGE=0
case "${1:-}" in --purge) PURGE=1 ;; "") ;; *) echo "usage: remove-display.sh [--purge]" >&2; exit 2 ;; esac
if [ "$TEST" != 1 ]; then systemctl disable --now cue-display.service 2>/dev/null || true; fi
rm -f "$UNIT" "$RULE"
for d in "$PREFIX" "$PREFIX.new" "$PREFIX.old"; do
    if [ -e "$d" ] || [ -L "$d" ]; then rm -rf "$d"; fi
done
if [ "$TEST" != 1 ]; then
    systemctl daemon-reload
    udevadm control --reload
fi
if [ "$PURGE" = 1 ]; then
    if [ -f "$CFG" ] || [ -L "$CFG" ]; then rm -f "$CFG"; fi      # only display.yaml, a file name fixed in paths.sh
    if [ "$TEST" != 1 ]; then
        if id cue-display >/dev/null 2>&1; then userdel cue-display || true; fi
        if getent group cue-display >/dev/null; then groupdel cue-display || true; fi
    fi
fi
echo "display adapter removed; cue.service was not touched."
echo "A tablet that is still plugged in keeps its device permissions until it is unplugged and replugged."
