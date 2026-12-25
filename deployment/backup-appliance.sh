#!/usr/bin/env bash
# Operator-run recovery backup of the Cue appliance's own configuration and installed code, and its non-destructive
# verification. Run it on the appliance as root (sudo) by the operator; nothing runs it automatically.
#
#   sudo deployment/backup-appliance.sh create /root/cue-backup-YYYYMMDD
#   sudo deployment/backup-appliance.sh verify /root/cue-backup-YYYYMMDD
#
# create  reads (never writes) the appliance and writes ONE new private directory: a gzip tar of the files below with
#         ownership and permissions preserved, version and package inventories, checksums, and a listing of the audio
#         cache. The audio cache itself (/var/lib/cue, regenerable from the USB setlist) is NOT archived.
# verify  checks the checksums, restores the archive into a temporary directory (never over the active install),
#         compares the restored files with what was recorded and with the live system, and removes the directory.
#
# Nothing here goes into Git: the archive holds /etc/cue/config.yaml (device identifiers) and must stay outside the
# repository and outside the USB setlist stick. There are no path overrides for the real appliance. The single test hook,
# CUE_BACKUP_TEST_ROOT, prefixes every path with a scratch directory below /tmp or /var/tmp, skips the root check and
# the system queries (systemd, accounts), so the automated tests cannot reach the real system.
set -euo pipefail
umask 077

ROOT=/
TEST=0
if [ -n "${CUE_BACKUP_TEST_ROOT:-}" ]; then
    TEST=1
    ROOT=$CUE_BACKUP_TEST_ROOT
    case $ROOT in /*) ;; *) echo "CUE_BACKUP_TEST_ROOT must be absolute" >&2; exit 1 ;; esac
    [ -d "$ROOT" ] && [ ! -L "$ROOT" ] || { echo "CUE_BACKUP_TEST_ROOT must be an existing real directory" >&2; exit 1; }
    REAL=$(cd "$ROOT" && pwd -P)
    case $REAL in /tmp/?*|/var/tmp/?*) ;; *) echo "CUE_BACKUP_TEST_ROOT must be below /tmp or /var/tmp" >&2; exit 1 ;; esac
    ROOT=$REAL
fi
R=${ROOT%/}          # "" for the real root, so "$R/etc/x" is /etc/x; never pass an empty directory to tar or cd

# Archived with the paths as the appliance has them, relative to the root. Every REQUIRED path must exist.
REQUIRED=(
    etc/cue/config.yaml
    etc/cue/display.yaml
    opt/cue
    opt/cue-display
    etc/systemd/system/cue.service
    etc/systemd/system/cue-display.service
    etc/udev/rules.d/70-cue-controller.rules
    etc/udev/rules.d/71-cue-display.rules
    etc/polkit-1/rules.d/50-cue-udisks.rules
    etc/systemd/logind.conf.d/50-cue.conf
    etc/systemd/sleep.conf.d/50-cue.conf
    etc/default/grub
    etc/fstab
    etc/hostname
)
# Archived when present: the enablement links (the enablement state is also written to systemd-state.txt).
OPTIONAL=(
    etc/systemd/system/multi-user.target.wants/cue.service
    etc/systemd/system/multi-user.target.wants/cue-display.service
)
MIN_FREE_KB=${CUE_BACKUP_MIN_FREE_KB:-262144}      # 256 MiB; the archive itself is a few hundred KB

die() { echo "backup-appliance: $*" >&2; exit 1; }
usage() { echo "usage: $0 create OUTDIR | verify OUTDIR" >&2; exit 2; }
need_root() { [ "$TEST" = 1 ] || [ "$(id -u)" = 0 ] || die "must run as root (sudo): config.yaml and the polkit rules are not readable otherwise"; }

[ $# -eq 2 ] || usage
CMD=$1
OUT=$2
case $CMD in create|verify) ;; *) usage ;; esac
case $OUT in /*) ;; *) die "OUTDIR must be an absolute path" ;; esac

archived_paths() { printf '%s\n' "${REQUIRED[@]}"; for p in "${OPTIONAL[@]}"; do [ -e "$R/$p" ] || [ -L "$R/$p" ] && echo "$p"; done; return 0; }

create() {
    need_root
    [ ! -e "$OUT" ] && [ ! -L "$OUT" ] || die "$OUT already exists; choose a new directory"
    local parent missing=0 p
    parent=$(dirname "$OUT")
    [ -d "$parent" ] || die "$parent does not exist"
    for p in "${REQUIRED[@]}"; do
        if [ ! -e "$R/$p" ] && [ ! -L "$R/$p" ]; then echo "backup-appliance: missing expected path: /$p" >&2; missing=1; fi
    done
    [ "$missing" = 0 ] || die "nothing written; fix or report the paths above (the layout is documented in docs/RELEASE-AND-RECOVERY.md)"
    local free_kb
    free_kb=$(df -Pk "$parent" | awk 'NR==2 {print $4}')
    [ "$free_kb" -ge "$MIN_FREE_KB" ] || die "only ${free_kb} KB free at $parent (need ${MIN_FREE_KB} KB); nothing written"

    mkdir -m 700 "$OUT"
    CREATING=1
    trap '[ "${CREATING:-0}" = 0 ] || { echo "backup-appliance: create failed; removing the incomplete $OUT" >&2; rm -rf -- "$OUT"; }' EXIT
    local paths=()
    mapfile -t paths < <(archived_paths)

    tar -C "$ROOT" --numeric-owner --exclude=__pycache__ -czpf "$OUT/appliance-config.tgz" -- "${paths[@]}"

    # Recorded from the live files: used later to prove the restored copy is the same.
    (cd "$ROOT" && find "${paths[@]}" -type f -not -path '*/__pycache__/*' -print0 | sort -z | xargs -0 sha256sum) > "$OUT/live-files.sha256"
    (cd "$ROOT" && find "${paths[@]}" \( -type f -o -type l \) -not -path '*/__pycache__/*' -print0 | sort -z \
        | xargs -0 stat -c $'%a\t%u:%g\t%n') > "$OUT/live-meta.txt"

    {
        echo "created: $(date -u +%Y-%m-%dT%H:%M:%SZ)"
        echo "host: $(cat "$R/etc/hostname")"
        echo "kernel: $(uname -r)"
        echo "debian_version: $(cat "$R/etc/debian_version" 2>/dev/null || echo unknown)"
        echo "cue_core_VERSION: $(cat "$R/opt/cue/VERSION" 2>/dev/null || echo 'none')"
        echo "cue_display_VERSION: $(cat "$R/opt/cue-display/VERSION" 2>/dev/null || echo 'none (the adapter tree has no VERSION file; compare live-files.sha256 with the repository)')"
        echo "grub_default:"; grep -E '^(GRUB_TIMEOUT|GRUB_CMDLINE_LINUX_DEFAULT|GRUB_TIMEOUT_STYLE)=' "$R/etc/default/grub" | sed 's/^/  /' || true
        echo "archived paths:"; printf '  /%s\n' "${paths[@]}"
        echo "NOT archived on purpose: /var/lib/cue (regenerable cache, see cache-listing.txt); BIOS/UEFI settings (manual, see docs)."
    } > "$OUT/inventory.txt"

    { find "$R/var/lib/cue" -maxdepth 3 -printf '%M %u:%g %s %p\n' 2>/dev/null || echo "(no /var/lib/cue)"; \
      du -sk "$R/var/lib/cue" 2>/dev/null | sed 's/^/size_kb: /' || true; } > "$OUT/cache-listing.txt"

    { df -Pk "$parent" "$R/" ; } > "$OUT/df.txt" 2>&1 || true

    if command -v dpkg-query >/dev/null 2>&1; then
        dpkg-query -W -f '${Package}\t${Version}\t${Architecture}\n' | sort > "$OUT/dpkg-all.tsv"
    else
        echo "(dpkg-query unavailable)" > "$OUT/dpkg-all.tsv"
    fi
    if command -v apt-mark >/dev/null 2>&1; then apt-mark showmanual | sort > "$OUT/apt-manual.txt"; else echo "(apt-mark unavailable)" > "$OUT/apt-manual.txt"; fi

    if [ "$TEST" = 1 ]; then
        echo "(test mode: not collected)" > "$OUT/systemd-state.txt"
        echo "(test mode: not collected)" > "$OUT/accounts.txt"
    else
        { for u in cue.service cue-display.service; do
              printf '%s enabled=%s active=%s\n' "$u" "$(systemctl is-enabled "$u" 2>&1 || true)" "$(systemctl is-active "$u" 2>&1 || true)"
          done
          systemctl list-unit-files 'cue*' --no-legend 2>&1 || true; } > "$OUT/systemd-state.txt"
        { getent passwd cue cue-display || true; getent group cue cue-display plugdev audio || true; } > "$OUT/accounts.txt"
    fi

    (cd "$OUT" && find . -maxdepth 1 -type f ! -name SHA256SUMS -printf '%f\0' | sort -z | xargs -0 sha256sum > SHA256SUMS)
    CREATING=0
    echo "created $OUT"
    sed -n '1,6p' "$OUT/inventory.txt"
    echo "archive: $(du -k "$OUT/appliance-config.tgz" | cut -f1) KB; whole directory: $(du -sk "$OUT" | cut -f1) KB"
    echo "Next: run '$0 verify $OUT', then copy the directory to storage outside the appliance (never the USB setlist stick, never Git)."
}

verify() {
    need_root
    [ -d "$OUT" ] || die "$OUT is not a directory"
    ( cd "$OUT" && sha256sum -c --quiet SHA256SUMS ) >/dev/null 2>&1 || { echo "integrity: FAILED (checksums do not match)"; exit 1; }
    tar -tzf "$OUT/appliance-config.tgz" >/dev/null 2>&1 || { echo "integrity: FAILED (archive unreadable)"; exit 1; }
    echo "integrity: ok ($(wc -l < "$OUT/SHA256SUMS") files checksummed; archive readable)"
    grep -E '^(created|cue_core_VERSION|cue_display_VERSION|kernel|debian_version):' "$OUT/inventory.txt" | sed 's/^/  /'

    TMPRESTORE=$(mktemp -d "${TMPDIR:-/tmp}/cue-backup-verify.XXXXXX")
    local tmp=$TMPRESTORE
    trap '[ -z "${TMPRESTORE:-}" ] || rm -rf "$TMPRESTORE"' EXIT
    tar -xpzf "$OUT/appliance-config.tgz" -C "$tmp" --numeric-owner

    if ! (cd "$tmp" && sha256sum -c --quiet "$OUT/live-files.sha256") >/dev/null 2>&1; then
        echo "restore: FAILED (a restored file differs from the recorded checksum)"; exit 1
    fi
    local bad=0 mode own name
    while IFS=$'\t' read -r mode own name; do
        if [ ! -e "$tmp/$name" ] && [ ! -L "$tmp/$name" ]; then echo "restore: MISSING $name"; bad=1; continue; fi
        [ "$(stat -c '%a' "$tmp/$name")" = "$mode" ] || { echo "restore: MODE DIFFERS $name"; bad=1; }
        if [ "$(id -u)" = 0 ]; then [ "$(stat -c '%u:%g' "$tmp/$name")" = "$own" ] || { echo "restore: OWNER DIFFERS $name"; bad=1; }; fi
    done < "$OUT/live-meta.txt"
    [ "$bad" = 0 ] || { echo "restore: FAILED (metadata)"; exit 1; }
    echo "restore: ok (restored copy equals the recorded files: contents, permissions$([ "$(id -u)" = 0 ] && echo ', ownership'))"

    local diff
    diff=$(cd "$R/" && sha256sum -c "$OUT/live-files.sha256" 2>/dev/null | grep -v ': OK$' | sed 's/: FAILED.*//' || true)
    if [ -z "$diff" ]; then
        echo "live: ok (restored copy equals the live system)"
    else
        while IFS= read -r f; do echo "live: DIFFERS FROM LIVE: $f"; done <<< "$diff"
        echo "live: the appliance changed since this backup was made (not an error; take a new backup if the change is intended)"
    fi
}

"$CMD"
