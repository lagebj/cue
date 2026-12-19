#!/bin/sh
# Make the managed controller udev rule match the local config, then ALWAYS ask udev to re-read and re-apply
# its rules, so that a failed or interrupted earlier run converges on the next one.
#   valid controller ids   -> install or replace the rule for exactly that USB id
#   disabled, no section, or the XXXX/YYYY placeholders -> remove the managed rule
#   invalid configuration  -> change nothing, do not touch udev, exit 2 (never treated as "disabled")
# Only the one managed file (and its own temp files) is touched; other rule files are never read or modified.
# The ids are read by the application's own parser (cue.config.controller_permission), normalised to four lowercase
# hex digits and re-checked here before they are used. Removing a rule does not change a device node that is
# already open or already permissioned; reconnect the controller or reboot for that.
# Usage: controller-rule.sh CONFIG TEMPLATE RULE_FILE    (UDEVADM overrides the udevadm command, for tests)
set -eu
CFG=$1; TEMPLATE=$2; RULE=$3
UDEVADM=${UDEVADM:-udevadm}
HERE=$(cd "$(dirname "$0")/.." && pwd)
new=""
trap '[ -z "$new" ] || rm -f "$new"' EXIT
rm -f "$RULE".new.*          # temp files left by an interrupted earlier run

DECISION=$(python3 -B - "$CFG" "$HERE" <<'PY'
import sys
try:
    import yaml
    sys.path.insert(0, sys.argv[2])
    from cue.config import controller_permission
    try:
        with open(sys.argv[1], encoding='utf-8') as f:
            data = yaml.safe_load(f)
    except OSError as e:
        print('invalid', e.strerror or e)
        raise SystemExit
    except yaml.YAMLError:
        print('invalid', 'invalid YAML')
        raise SystemExit
    kind, vid, pid, problem = controller_permission(data)
    print(kind, vid, pid) if kind != 'invalid' else print('invalid', problem.replace('\n', ' '))
except SystemExit:
    pass
except Exception as e:      # an installer that cannot decide must say so, not guess
    print('invalid', f'cannot evaluate the configuration ({type(e).__name__})')
PY
)
set -- $DECISION
kind=${1:-invalid}
case "$kind" in
    grant)
        case "${2:-}${3:-}" in
            [0-9a-f][0-9a-f][0-9a-f][0-9a-f][0-9a-f][0-9a-f][0-9a-f][0-9a-f]) ;;
            *) echo "controller-rule: refusing unvalidated ids" >&2; exit 2 ;;
        esac
        new="$RULE.new.$$"
        sed -e "s/XXXX/$2/" -e "s/YYYY/$3/" "$TEMPLATE" | grep -v '^#' > "$new"
        chmod 0644 "$new"
        mv "$new" "$RULE"; new=""
        echo "controller permission installed for $2:$3"
        ;;
    none)
        if [ -e "$RULE" ]; then
            rm -f "$RULE"
            echo "controller disabled, absent or unconfigured in $CFG: removed the managed udev rule." \
                 "Device nodes already open keep their permissions until the controller is reconnected or the appliance reboots."
        else
            echo "controller disabled, absent or unconfigured in $CFG: no udev rule installed"
        fi
        ;;
    *)
        shift
        echo "controller-rule: invalid controller configuration in $CFG: $*; the existing udev rule is left unchanged" >&2
        exit 2
        ;;
esac
"$UDEVADM" control --reload || { echo "controller-rule: 'udevadm control --reload' failed; run the installer again" >&2; exit 1; }
"$UDEVADM" trigger --subsystem-match=input --action=change \
    || { echo "controller-rule: 'udevadm trigger' failed; run the installer again" >&2; exit 1; }
