#!/bin/sh
# Install the OPTIONAL wired display adapter as an ISOLATED deployment, beside a running Cue appliance and without
# touching it:   sudo deployment/display/install-display.sh
#
# Everything the adapter needs (the cue package files it imports: __init__, logs, presentation, display/) is copied into
# its own root-owned tree, /opt/cue-display. /opt/cue, /etc/cue/config.yaml, /var/lib/cue, cue.service, the controller
# udev rules and the login/power policy are not read for modification and not changed; nothing is enabled, started or
# restarted, and nothing reboots. Idempotent. Remove again with deployment/display/remove-display.sh.
#
# Environment: CUE_SKIP_APT=1       do not install packages (they must already be present: this is verified first)
#              CUE_DISPLAY_CONFIG   display configuration, default /etc/cue/display.yaml (never overwritten)
#              CUE_DISPLAY_PREFIX   install tree, default /opt/cue-display
#              CUE_DISPLAY_PREFLIGHT=1  run every check against a staged copy, change NOTHING, no root needed
set -eu
SRC=$(cd "$(dirname "$0")/../.." && pwd)
CFG=${CUE_DISPLAY_CONFIG:-/etc/cue/display.yaml}
PREFIX=${CUE_DISPLAY_PREFIX:-/opt/cue-display}
CORE=${CUE_CORE_ROOT:-/opt/cue}
STATUS=${CUE_STATUS_FILE:-/run/cue/status.json}
RULE=/etc/udev/rules.d/71-cue-display.rules
PY=${CUE_PYTHON:-/usr/bin/python3}
PREFLIGHT=${CUE_DISPLAY_PREFLIGHT:-0}
[ "$PREFLIGHT" = 1 ] || [ "$(id -u)" -eq 0 ] || { echo "run as root (sudo)" >&2; exit 1; }
fail() { echo "$*" >&2; echo "Nothing was changed." >&2; exit 1; }

# --- 1. stage the exact tree that would be installed, in a private temporary directory ------------------------------
STAGE=$(mktemp -d)
NEWRULE=$STAGE/rule
trap 'rm -rf "$STAGE"' EXIT
mkdir -p "$STAGE/tree/cue/display"
for f in __init__.py logs.py presentation.py; do install -m 0644 "$SRC/cue/$f" "$STAGE/tree/cue/$f"; done
for f in "$SRC"/cue/display/*.py; do install -m 0644 "$f" "$STAGE/tree/cue/display/"; done
ls "$SRC"/tests/fixtures/status/*.json >/dev/null 2>&1 || fail "the checkout is incomplete (tests/fixtures/status is missing)."
mkdir -p "$STAGE/tree/tests/fixtures/status"      # the controlled fixtures for bring-up (cue-display replay); data only
for f in "$SRC"/tests/fixtures/status/*.json; do install -m 0644 "$f" "$STAGE/tree/tests/fixtures/status/"; done
install -m 0755 "$SRC/deployment/display/cue-display" "$STAGE/tree/cue-display"
RUN="$PY -I $STAGE/tree/cue-display"       # the very invocation the service uses, from the staged tree
# Python needs PyYAML for the configuration (a core dependency, already present on an installed appliance).
$PY -I -c 'import yaml' 2>/dev/null || fail "python3-yaml is missing (a Cue core dependency); install the core first."

# --- 2. validate the configuration, from an unrelated working directory ---------------------------------------------
[ -f "$CFG" ] || fail "$CFG is missing: copy examples/display.yaml, set the display's USB ids and usb_port (lsusb, lsusb -t)."
set +e
(cd / && $RUN --config "$CFG" --udev-rule > "$NEWRULE" 2> "$STAGE/err")
rc=$?
set -e
case $rc in
    0) ;;
    2) cat "$STAGE/err" >&2; fail "invalid display configuration $CFG." ;;
    *) cat "$STAGE/err" >&2; fail "the adapter could not start (exit $rc): the installed code is broken or incomplete, not the configuration." ;;
esac

# --- 3. the core must publish a contract this adapter understands (never upgraded here) -----------------------------
if [ -f "$CORE/cue/presentation.py" ]; then
    want=$($PY -I -c 'import sys; sys.path.insert(0, sys.argv[1]); import cue.presentation as p; print(p.SCHEMA, p.SUPPORTED_SCHEMA_VERSIONS)' "$STAGE/tree")
    have=$($PY -I -c 'import sys; sys.path.insert(0, sys.argv[1]); import cue.presentation as p; print(p.SCHEMA, p.SUPPORTED_SCHEMA_VERSIONS)' "$CORE" 2>/dev/null) \
        || fail "$CORE does not provide a readable status contract (cue.presentation): the installed Cue is older than this adapter supports. Not upgrading Cue here."
    [ "$want" = "$have" ] || fail "contract mismatch: installed Cue publishes '$have', this adapter expects '$want'. Not upgrading Cue here."
else
    fail "$CORE/cue/presentation.py not found: no compatible Cue is installed. Not installing the core here."
fi
if [ -e "$STATUS" ]; then
    (cd / && $RUN --config "$CFG" --check-status) || fail "$STATUS is present but is not a live, compatible status (see above). Is the installed Cue the revision that publishes the status contract?"
else
    echo "note: $STATUS is absent (Cue not running); the adapter will wait. The contract was checked against $CORE."
fi

# --- 4. dependencies are verified BEFORE the appliance is modified ---------------------------------------------------
if ! (cd / && $RUN --config "$CFG" --check-deps >/dev/null 2>&1); then
    [ "$PREFLIGHT" != 1 ] || fail "PyUSB/libusb are not usable (python3-usb, libusb-1.0-0)."
    [ "${CUE_SKIP_APT:-0}" != 1 ] || fail "CUE_SKIP_APT=1 but PyUSB/libusb are not usable: install python3-usb and libusb-1.0-0 first."
    apt-get install -y --no-install-recommends python3-usb libusb-1.0-0
    (cd / && $RUN --config "$CFG" --check-deps >/dev/null) || fail "PyUSB/libusb are still not usable after installation."
fi
if [ "$PREFLIGHT" = 1 ]; then
    echo "preflight OK: configuration valid, contract compatible, dependencies usable. Nothing was installed."
    exit 0
fi

# --- 5. install (the first change to the appliance; all of it is display-specific) -----------------------------------
getent group cue-display >/dev/null || groupadd --system cue-display
id cue-display >/dev/null 2>&1 || useradd --system --gid cue-display --home-dir /nonexistent --no-create-home --shell /usr/sbin/nologin cue-display
rm -rf "$PREFIX.new"
install -d -m 0755 -o root -g root "$(dirname "$PREFIX")"
cp -a "$STAGE/tree" "$PREFIX.new"
chown -R root:root "$PREFIX.new"
chmod -R go-w "$PREFIX.new"
rm -rf "$PREFIX.old"
[ ! -e "$PREFIX" ] || mv "$PREFIX" "$PREFIX.old"
mv "$PREFIX.new" "$PREFIX"
rm -rf "$PREFIX.old"
install -d /etc/udev/rules.d
install -m 0644 "$NEWRULE" "$RULE.new"
mv -f "$RULE.new" "$RULE"
sed "s#@PREFIX@#$PREFIX#g; s#@CONFIG@#$CFG#g" "$SRC/deployment/display/cue-display.service" > "$STAGE/unit"
install -m 0644 "$STAGE/unit" /etc/systemd/system/cue-display.service
systemctl daemon-reload
udevadm control --reload
udevadm trigger --subsystem-match=usb --action=change
echo "installed the display adapter into $PREFIX (service disabled and not started; Cue untouched)."
echo "check:  sudo -u cue-display $PREFIX/cue-display --config $CFG --list"
echo "start:  sudo systemctl start cue-display.service     (enable only after the hardware validation)"
