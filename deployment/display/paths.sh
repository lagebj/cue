# Sourced by install-display.sh and remove-display.sh. Fixed operational paths; there are NO path overrides for the
# real appliance. The single test hook, CUE_DISPLAY_TEST_ROOT, prefixes every path with a scratch directory below /tmp
# or /var/tmp (or $TMPDIR) and switches off every system-level action (accounts, systemd, udev, apt), so a test can run
# the real scripts, including their deletions, without being able to reach /opt/cue, /etc/cue or /var/lib/cue.
ROOT=
TEST=0
if [ -n "${CUE_DISPLAY_TEST_ROOT:-}" ]; then
    TEST=1
    ROOT=$CUE_DISPLAY_TEST_ROOT
    case $ROOT in /*) ;; *) echo "CUE_DISPLAY_TEST_ROOT must be absolute" >&2; exit 1 ;; esac
    case $ROOT/ in */../*|*/./*|*//*) echo "CUE_DISPLAY_TEST_ROOT must be a plain path" >&2; exit 1 ;; esac
    [ -d "$ROOT" ] && [ ! -L "$ROOT" ] || { echo "CUE_DISPLAY_TEST_ROOT must be an existing real directory" >&2; exit 1; }
    REAL=$(cd "$ROOT" && pwd -P)
    case $REAL in /tmp/?*|/var/tmp/?*) ;; *) if [ -n "${TMPDIR:-}" ] && [ "${REAL#"$(cd "$TMPDIR" && pwd -P)"/}" != "$REAL" ]; then :; else echo "CUE_DISPLAY_TEST_ROOT must be below /tmp or /var/tmp" >&2; exit 1; fi ;; esac
    ROOT=$REAL
fi
PREFIX=$ROOT/opt/cue-display          # the ONLY tree this integration creates or deletes
CORE=$ROOT/opt/cue                    # read only: the installed Cue whose status contract is checked
CFG=$ROOT/etc/cue/display.yaml        # the display configuration; never /etc/cue/config.yaml
UNIT=$ROOT/etc/systemd/system/cue-display.service
RULE=$ROOT/etc/udev/rules.d/71-cue-display.rules
MARKER=.cue-display-install           # written into the tree by the installer: proof that a directory is ours

# A directory may be replaced or deleted only if it is a real directory (not a symlink) carrying our marker.
is_ours() { [ -d "$1" ] && [ ! -L "$1" ] && [ -f "$1/$MARKER" ] && [ ! -L "$1/$MARKER" ]; }
# Refuse anything at $1 that is not absent or ours.
check_tree() {
    for d in "$1" "$1.new" "$1.old"; do
        if [ -e "$d" ] || [ -L "$d" ]; then
            is_ours "$d" || return 1
        fi
    done
}
