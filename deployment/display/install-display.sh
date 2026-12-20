#!/bin/sh
# Install the OPTIONAL wired display adapter on the appliance. Run as root, deliberately, from a checkout that has already
# been installed with deployment/install.sh (the adapter code is part of /opt/cue):  sudo deployment/display/install-display.sh
# Idempotent. It installs the unit and a narrow udev rule and creates the cue-display account. It does NOT enable or start
# anything, does not touch cue.service, /etc/cue/config.yaml or /var/lib/cue, and never reboots.
# Remove again with deployment/display/remove-display.sh.
set -eu
[ "$(id -u)" -eq 0 ] || { echo "run as root (sudo)" >&2; exit 1; }
SRC=$(cd "$(dirname "$0")/../.." && pwd)
CFG=${CUE_DISPLAY_CONFIG:-/etc/cue/display.yaml}
RULE=/etc/udev/rules.d/71-cue-display.rules

[ -d /opt/cue/cue/display ] || { echo "/opt/cue/cue/display is missing: run deployment/install.sh from this checkout first (it only copies files)" >&2; exit 1; }
[ -f "$CFG" ] || { echo "$CFG is missing: copy examples/display.yaml and set the display's USB ids (lsusb). Nothing was changed." >&2; exit 1; }
# Validate and generate BEFORE changing anything. Placeholder or invalid ids make this fail.
NEWRULE=$(mktemp)
trap 'rm -f "$NEWRULE"' EXIT
PYTHONPATH=/opt/cue python3 -I -m cue.display --config "$CFG" --udev-rule > "$NEWRULE" || { echo "invalid $CFG; nothing was changed" >&2; exit 1; }

if [ "${CUE_SKIP_APT:-0}" != 1 ]; then
    apt-get install -y --no-install-recommends python3-usb libusb-1.0-0
fi
getent group cue-display >/dev/null || groupadd --system cue-display
id cue-display >/dev/null 2>&1 || useradd --system --gid cue-display --home-dir /nonexistent --no-create-home --shell /usr/sbin/nologin cue-display

install -d /etc/udev/rules.d
install -m 0644 "$NEWRULE" "$RULE.new"
mv -f "$RULE.new" "$RULE"
install -m 0644 "$SRC/deployment/display/cue-display.service" /etc/systemd/system/cue-display.service
systemctl daemon-reload
udevadm control --reload
udevadm trigger --subsystem-match=usb --action=change
echo "installed the display adapter (disabled). Check it:  sudo -u cue-display env PYTHONPATH=/opt/cue python3 -m cue.display --config $CFG --list"
echo "then, deliberately:  systemctl start cue-display.service   (and systemctl enable it only after the hardware validation)"
