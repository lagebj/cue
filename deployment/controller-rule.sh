#!/bin/sh
# Make the managed controller udev rule match the local config: install or replace it for the ONE configured
# controller, or remove it when the controller is disabled or its ids are unset. Touches only the one managed
# file; unrelated operator rules are never read or modified. Idempotent: reloads udev only when the rule changed.
# Usage: controller-rule.sh CONFIG TEMPLATE RULE_FILE      (UDEVADM overrides the udevadm command, for tests)
set -eu
CFG=$1; TEMPLATE=$2; RULE=$3
UDEVADM=${UDEVADM:-udevadm}
IDS=$(python3 - "$CFG" <<'PY'
import sys, yaml
c = (yaml.safe_load(open(sys.argv[1])) or {}).get('controller') or {}
d = c.get('device') or {}
v, p = str(d.get('vendor_id', '')).lower(), str(d.get('product_id', '')).lower()
if c.get('enabled') and len(v) == 4 and len(p) == 4 and v != 'xxxx' and p != 'yyyy':
    print(v, p)
PY
)
changed=0
if [ -n "$IDS" ]; then
    set -- $IDS
    new="$RULE.new.$$"
    sed -e "s/XXXX/$1/" -e "s/YYYY/$2/" "$TEMPLATE" | grep -v '^#' > "$new"
    chmod 0644 "$new"
    if [ -f "$RULE" ] && cmp -s "$new" "$RULE"; then
        rm -f "$new"
        echo "controller permission already installed for $1:$2"
    else
        mv "$new" "$RULE"
        changed=1
        echo "controller permission installed for $1:$2"
    fi
else
    if [ -e "$RULE" ]; then
        rm -f "$RULE"
        changed=1
        echo "controller disabled or ids unset in $CFG: removed the managed udev rule." \
             "Already-open device nodes keep their permissions until the controller is reconnected or the appliance reboots."
    else
        echo "controller disabled or ids unset in $CFG: no udev rule installed"
    fi
fi
if [ "$changed" -eq 1 ]; then
    "$UDEVADM" control --reload
    "$UDEVADM" trigger --subsystem-match=input --action=change
fi
