#!/bin/sh
# Read-only preflight for dedicated-device provisioning of the Cue Display tablet (docs/DISPLAY-PROVISIONING.md, stage A/C).
# Run on the machine the tablet is attached to (the appliance's `adb`), by the operator. It changes NOTHING on the tablet:
# every adb command passes through ro(), which refuses anything outside a fixed list of inspection commands.
# Usage: preflight.sh [output-directory]       (the output stays on this machine; do not commit it: it names the device)
set -eu
OUT=${1:-"$HOME/cue-display-preflight-$(date +%Y-%m-%d-%H%M)"}
PKG=local.cue.display

command -v adb >/dev/null 2>&1 || { echo "adb is not installed here" >&2; exit 2; }
mkdir -p "$OUT"

# The only things this script may ask the tablet. Anything else is refused before it is sent.
ro() {
    case "$*" in
        "getprop ro."*|"getprop persist.sys.timezone") ;;
        "pm list packages"|"pm list packages "*|"pm list users"|"pm list features"|"pm path $PKG") ;;
        "dumpsys package $PKG"|"dumpsys device_policy"|"dumpsys account"|"dumpsys battery"|"dumpsys user") ;;
        "settings get global device_provisioned"|"settings get secure user_setup_complete"|"settings get global adb_enabled") ;;
        "settings get global stay_on_while_plugged_in"|"settings get system screen_off_timeout") ;;
        "settings get system screen_brightness"|"settings get system screen_brightness_mode") ;;
        "ls /data/system/device_owner.xml") ;;     # the file Android keeps when a device owner is set
        "dpm") ;;                      # without arguments `dpm` prints its usage and does nothing else
        *) echo "preflight refuses a non-read-only command: $*" >&2; exit 3 ;;
    esac
    adb shell "$@" | tr -d '\r'
}

section() { printf '\n== %s ==\n' "$1"; }

section "adb"
STATE=$(adb get-state 2>/dev/null || true)
echo "state: ${STATE:-none}"
[ "$STATE" = "device" ] || { echo "no authorised device: attach the tablet, enable USB debugging and accept the RSA prompt"; exit 1; }

section "device identity (no serial number is printed)"
for p in ro.product.manufacturer ro.product.model ro.build.version.release ro.build.version.sdk ro.product.cpu.abi ro.build.fingerprint; do
    printf '%s=%s\n' "$p" "$(ro getprop $p)"
done

section "Cue Display package"
ro pm list packages "$PKG" || true
ro dumpsys package "$PKG" | grep -E "versionCode|versionName|firstInstallTime|lastUpdateTime|userId=|targetSdk" | head -8 || true
APKPATH=$(ro pm path "$PKG" | sed 's/^package://' | head -1)
if [ -n "$APKPATH" ]; then
    adb pull "$APKPATH" "$OUT/installed.apk" >/dev/null 2>&1 || true
    if [ -f "$OUT/installed.apk" ]; then
        echo "installed APK sha256: $(sha256sum "$OUT/installed.apk" | cut -d' ' -f1)"
        if command -v unzip >/dev/null 2>&1 && command -v openssl >/dev/null 2>&1; then
            CERT=$(unzip -Z1 "$OUT/installed.apk" 'META-INF/*.RSA' 'META-INF/*.DSA' 'META-INF/*.EC' 2>/dev/null | head -1 || true)
            if [ -n "$CERT" ]; then
                unzip -p "$OUT/installed.apk" "$CERT" | openssl pkcs7 -inform DER -print_certs 2>/dev/null | openssl x509 -noout -fingerprint -sha256 2>/dev/null \
                    | sed 's/^/installed signing certificate /' || true
            fi
        else
            echo "(unzip or openssl missing: compare the signing certificate on the build machine with apksigner verify --print-certs)"
        fi
    fi
else
    echo "Cue Display is NOT installed"
fi

section "device administration"
ro dumpsys device_policy > "$OUT/device_policy.txt" || true
grep -iE "device owner|profile owner|Admin|admin" "$OUT/device_policy.txt" | head -20 || true
# Android 5.0 does not print the owner in `dumpsys device_policy`; its owner file is the reliable sign (seen on the ZenPad)
if ro ls /data/system/device_owner.xml 2>/dev/null | grep -q "device_owner.xml" && ! ro ls /data/system/device_owner.xml 2>&1 | grep -qi "no such"; then echo "RESULT: a device owner is recorded (/data/system/device_owner.xml exists)"
elif grep -qiE "Device Owner:|deviceOwner" "$OUT/device_policy.txt" 2>/dev/null; then echo "RESULT: a device owner is recorded (see $OUT/device_policy.txt)"
else echo "RESULT: no device owner is recorded"; fi
ro pm list features | grep -E "device_admin|managed_users|usb.accessory|software.live_wallpaper" || true
echo "dpm usage (proves the command exists, nothing is run):"
ro dpm 2>&1 | head -12 || true

section "provisioning conditions (Android may refuse set-device-owner when these are not clean)"
echo "device_provisioned=$(ro settings get global device_provisioned)"
echo "user_setup_complete=$(ro settings get secure user_setup_complete)"
ro pm list users
ro dumpsys account > "$OUT/accounts.txt" || true
grep -E "Accounts: *[0-9]+" "$OUT/accounts.txt" || echo "(no account summary line found; see $OUT/accounts.txt)"

section "settings and power (inspection only)"
for s in "global adb_enabled" "global stay_on_while_plugged_in" "system screen_off_timeout" "system screen_brightness" "system screen_brightness_mode"; do
    printf '%s=%s\n' "$s" "$(ro settings get $s)"
done
ro dumpsys battery | grep -E "AC powered|USB powered|status|level|voltage|temperature" || true

section "package inventory (to $OUT; classification is the operator's, stage F)"
ro pm list packages -f > "$OUT/packages-all.txt" || true
ro pm list packages -s > "$OUT/packages-system.txt" || true
ro pm list packages -3 > "$OUT/packages-third-party.txt" || true
ro pm list packages -d > "$OUT/packages-disabled.txt" || true
for f in all system third-party disabled; do printf '%s: %s\n' "$f" "$(wc -l < "$OUT/packages-$f.txt")"; done

echo
echo "Nothing was changed on the tablet. Files are in $OUT (they identify the device: keep them out of Git)."
echo "Whether 'dpm set-device-owner' will be accepted on this ROM is only known by attempting it (stage C, with the operator's approval)."
