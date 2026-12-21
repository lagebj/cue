#!/bin/sh
# Read-only: which installed packages hold android.permission.DUMP (or another named permission) on the attached tablet.
# android.permission.DUMP is signature|system|development on Android 5.0, so it is NOT limited to the ADB shell: any package
# signed with the platform key or installed in the system partition may hold it, and that decides who can send the Cue
# Display PIN-reset broadcast (docs/DISPLAY-PROVISIONING.md, "Trust boundary of the PIN reset").
# It changes NOTHING on the tablet and prints no serial number. Package names stay on this machine; do not commit them.
# Usage: permission-holders.sh [permission]        (default android.permission.DUMP)
set -eu
PERM=${1:-android.permission.DUMP}
case "$PERM" in
    *[!A-Za-z0-9._]*|"") echo "not a permission name: $PERM" >&2; exit 2 ;;
esac
command -v adb >/dev/null 2>&1 || { echo "adb is not installed here" >&2; exit 2; }
[ "$(adb get-state 2>/dev/null || true)" = "device" ] || { echo "no authorised device attached" >&2; exit 1; }

# Only two kinds of question are ever sent: the package list and one package's own dump.
ro() {
    case "$*" in
        "pm list packages") ;;
        "dumpsys package "*) case "${3:-}" in *[!A-Za-z0-9._]*|"") echo "refused package name" >&2; exit 3 ;; esac ;;
        *) echo "permission-holders refuses a non-read-only command: $*" >&2; exit 3 ;;
    esac
    adb shell "$@" | tr -d '\r'
}

TOTAL=0; PARSED=0; HOLDERS=""
for pkg in $(ro pm list packages | sed 's/^package://' | sort); do
    TOTAL=$((TOTAL + 1))
    DUMP=$(ro dumpsys package "$pkg" || true)
    # A dump that lists no permissions at all cannot show who holds one: count what could be read, so a format this ROM does
    # not print is reported as "could not tell" and never as "nobody holds it".
    if printf '%s\n' "$DUMP" | grep -qE "grantedPermissions:|install permissions:"; then
        PARSED=$((PARSED + 1))
    fi
    if printf '%s\n' "$DUMP" | awk -v p="$PERM" '
        /grantedPermissions:|install permissions:/ { on = 1; next }
        /^[^ ]/ || /^  [A-Za-z]/ { if ($0 !~ /permissions:/) on = 0 }
        on && index($0, p) { if ($0 !~ /granted=false/) found = 1 }
        END { exit(found ? 0 : 1) }'; then
        HOLDERS="$HOLDERS $pkg"
    fi
done

echo "permission: $PERM"
echo "packages inspected: $TOTAL, with a readable permission list: $PARSED"
N=0; for h in $HOLDERS; do N=$((N + 1)); done
echo "packages holding it: $N"
for h in $HOLDERS; do echo "  $h"; done
if [ "$PARSED" -eq 0 ]; then
    echo "RESULT: could not tell (no package dump listed permissions in a format this script reads)"
elif [ "$N" -eq 0 ]; then
    echo "RESULT: no installed package is recorded as holding it (the ADB shell and the system hold it outside this list)"
else
    echo "RESULT: $N installed package(s) hold it: any of them could send a broadcast protected by it"
fi
echo "Nothing was changed on the tablet."
