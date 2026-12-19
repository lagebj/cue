#!/bin/sh
# Install or upgrade the Cue appliance on Debian 13. Run as root from a checkout:  sudo deployment/install.sh
# Idempotent. Preserves /etc/cue/config.yaml and /var/lib/cue. Does NOT enable or start the service, reboot,
# or touch networking. Keeps no copy of the previous application version.
set -eu
[ "$(id -u)" -eq 0 ] || { echo "run as root (sudo)" >&2; exit 1; }
SRC=$(cd "$(dirname "$0")/.." && pwd)
CFG=/etc/cue/config.yaml

if [ "${CUE_SKIP_APT:-0}" != 1 ]; then
    apt-get install -y --no-install-recommends python3 python3-yaml python3-evdev mpv ffmpeg alsa-utils \
        udisks2 polkitd usbutils util-linux
fi

getent group cue-input >/dev/null || groupadd --system cue-input
if id cue >/dev/null 2>&1; then
    usermod -aG audio,cue-input cue
else
    useradd --system --user-group --home-dir /var/lib/cue --shell /usr/sbin/nologin --groups audio,cue-input cue
fi

# Application: root-owned, not writable by the service account. Replace atomically-ish, leave no old copy.
VERSION=$(cat "$SRC/VERSION" 2>/dev/null || git -C "$SRC" describe --always --dirty 2>/dev/null || echo unknown)
rm -rf /opt/cue.new
mkdir -p /opt/cue.new
cp -R "$SRC/cue" /opt/cue.new/cue
mkdir -p /opt/cue.new/docs
cp "$SRC/docs/QUICKSTART.md" /opt/cue.new/docs/ 2>/dev/null || true
find /opt/cue.new -name __pycache__ -type d -prune -exec rm -rf {} +
echo "$VERSION" > /opt/cue.new/VERSION
chown -R root:root /opt/cue.new
chmod -R u=rwX,go=rX /opt/cue.new
rm -rf /opt/cue.old
[ -d /opt/cue ] && mv /opt/cue /opt/cue.old
mv /opt/cue.new /opt/cue
rm -rf /opt/cue.old

# Configuration: never overwritten.
install -d -m 0755 /etc/cue
if [ ! -e "$CFG" ]; then
    install -m 0640 -o root -g cue "$SRC/examples/config.appliance.yaml" "$CFG"
    echo "created $CFG from the example: set the controller ids, then verify with: sudo -u cue python3 -I -c 'import sys; sys.path.insert(0,\"/opt/cue\"); import cue.config as c; c.load(\"$CFG\")'"
fi

# State: preserved. Ownership is corrected without deleting anything.
install -d -m 0750 -o cue -g cue /var/lib/cue
install -d -m 0700 -o cue -g cue /var/lib/cue/setlists
chown -R cue:cue /var/lib/cue

# udisks2 mount permission for the service account only (works without a login session).
mkdir -p /etc/polkit-1/rules.d   # only creates it if missing; never changes an existing directory's mode/owner
install -m 0644 "$SRC/deployment/polkit/50-cue-udisks.rules.example" /etc/polkit-1/rules.d/50-cue-udisks.rules

# Narrow input permission for the ONE configured controller (ids come from the local config, not from Git).
RULE=/etc/udev/rules.d/70-cue-controller.rules
IDS=$(python3 - "$CFG" <<'PY'
import sys, yaml
c = (yaml.safe_load(open(sys.argv[1])) or {}).get('controller') or {}
d = c.get('device') or {}
v, p = str(d.get('vendor_id', '')).lower(), str(d.get('product_id', '')).lower()
if c.get('enabled') and len(v) == 4 and len(p) == 4 and v != 'xxxx':
    print(v, p)
PY
)
if [ -n "$IDS" ]; then
    set -- $IDS
    sed -e "s/XXXX/$1/" -e "s/YYYY/$2/" "$SRC/deployment/udev/70-cue-controller.rules.example" | grep -v '^#' > "$RULE"
    chmod 0644 "$RULE"
    udevadm control --reload
    udevadm trigger --subsystem-match=input --action=change
    echo "controller permission installed for $1:$2"
else
    echo "controller disabled or ids unset in $CFG: no udev rule installed"
fi

# Power button and sleep policy.
install -d /etc/systemd/logind.conf.d /etc/systemd/sleep.conf.d
install -m 0644 "$SRC/deployment/logind/50-cue.conf" /etc/systemd/logind.conf.d/50-cue.conf
install -m 0644 "$SRC/deployment/logind/50-cue-sleep.conf" /etc/systemd/sleep.conf.d/50-cue.conf
systemctl kill -s HUP systemd-logind 2>/dev/null || true

install -m 0644 "$SRC/deployment/systemd/cue.service" /etc/systemd/system/cue.service
systemctl daemon-reload
echo "installed $VERSION. Enable and start are explicit: systemctl enable --now cue.service"
