#!/usr/bin/env bash
# Provision the optional SECONDARY ("creative") SSD of a Cue appliance (ADR 0044). Run on the appliance.
#
#   provision-creative-ssd.sh --serial <ID_SERIAL_SHORT> --model <substring> --size-bytes <N>          # check only (default)
#   sudo provision-creative-ssd.sh --serial ... --model ... --size-bytes ... --apply                     # destructive
#
# Fail-closed: the target is selected ONLY by its exact serial number and must also match the model substring and the exact size;
# /dev/sdX names are never trusted. It refuses anything that is mounted, used as swap, held by device-mapper/md, shares a disk with
# /, /boot/efi or /var/lib/cue, or that already carries a CUE-CREATIVE filesystem (no silent reformat; --reformat is explicit).
# It never touches any other disk, never installs software, never starts a service and never restarts Cue.
# The serial is an argument and never stored in the repository.
set -euo pipefail

MOUNTPOINT=/srv/cue/creative
LABEL=CUE-CREATIVE
SERVICE_USER=cue
SERIAL='' MODEL='' SIZE='' APPLY=0 REFORMAT=0

die() { echo "REFUSED: $*" >&2; exit 2; }
note() { echo "== $*"; }

while [ $# -gt 0 ]; do
  case "$1" in
    --serial) SERIAL=${2:-}; shift 2 ;;
    --model) MODEL=${2:-}; shift 2 ;;
    --size-bytes) SIZE=${2:-}; shift 2 ;;
    --apply) APPLY=1; shift ;;
    --reformat) REFORMAT=1; shift ;;
    *) die "unknown argument $1" ;;
  esac
done
[ -n "$SERIAL" ] && [ -n "$MODEL" ] && [ -n "$SIZE" ] || die "--serial, --model and --size-bytes are all required"
case "$SIZE" in ''|*[!0-9]*) die "--size-bytes must be an integer" ;; esac
PATH=$PATH:/usr/sbin:/sbin
[ "$APPLY" = 0 ] || [ "$(id -u)" = 0 ] || die "--apply needs root"

# 1. positive identification: exactly one whole disk with this serial, model and size ---------------------------------------
matches=()
for d in /sys/block/*; do
  n=${d##*/}; case "$n" in loop*|ram*|dm-*|md*|sr*|zram*|nbd*) continue ;; esac
  s=$(udevadm info -q property -n "/dev/$n" 2>/dev/null | sed -n 's/^ID_SERIAL_SHORT=//p')
  [ "$s" = "$SERIAL" ] && matches+=("$n")
done
[ "${#matches[@]}" -eq 1 ] || die "expected exactly one disk with that serial, found ${#matches[@]}"
DISK=${matches[0]}; DEV=/dev/$DISK
props=$(udevadm info -q property -n "$DEV")
model=$(sed -n 's/^ID_MODEL=//p' <<<"$props"); bus=$(sed -n 's/^ID_BUS=//p' <<<"$props")
bytes=$(( $(cat "/sys/block/$DISK/size") * 512 ))
[[ "$model" == *"$MODEL"* ]] || die "model '$model' does not contain '$MODEL'"
[ "$bytes" = "$SIZE" ] || die "size $bytes differs from $SIZE"
[ "$(cat "/sys/block/$DISK/removable")" = 0 ] || die "removable device"
[ "$(cat "/sys/block/$DISK/queue/rotational")" = 0 ] || die "not a solid-state disk"
[ "$bus" = ata ] || die "unexpected bus '$bus'"
note "target: $DEV model=$model size=$bytes bytes bus=$bus (serial matched, not printed)"

# 2. safety: it must not back anything the appliance runs on ---------------------------------------------------------------
parts=$(lsblk -nr -o NAME "$DEV" | tail -n +2 || true)
for x in "$DISK" $parts; do
  grep -qE "^/dev/$x " /proc/mounts && die "/dev/$x is mounted"
  swapon --noheadings --show=NAME | grep -qx "/dev/$x" && die "/dev/$x is swap"
  [ -n "$(ls -A "/sys/class/block/$x/holders" 2>/dev/null)" ] && die "/dev/$x is held by device-mapper or md"
done
for p in / /boot /boot/efi /var/lib/cue /opt/cue /etc/cue; do
  src=$(findmnt -n -o SOURCE -T "$p" 2>/dev/null || true); [ -n "$src" ] || continue
  top=$(lsblk -no PKNAME "$src" 2>/dev/null | head -1); [ -n "$top" ] || top=${src#/dev/}
  [ "$top" != "$DISK" ] || die "$p is backed by the target disk"
done
note "not mounted, not swap, no holders; / /boot/efi /var/lib/cue are on other disks"
note "existing contents (will be destroyed by --apply):"; lsblk -o NAME,SIZE,FSTYPE,LABEL,UUID,PTTYPE "$DEV"
wipefs --no-act "$DEV" "/dev/${DISK}"?* 2>/dev/null || true

if blkid -L "$LABEL" >/dev/null 2>&1 && [ "$REFORMAT" = 0 ]; then
  existing=$(blkid -L "$LABEL")
  case "$existing" in "/dev/$DISK"*) die "a $LABEL filesystem already exists on the target; use --reformat to destroy it" ;;
                      *) die "a $LABEL filesystem exists on another device ($existing)" ;; esac
fi
[ "$APPLY" = 1 ] || { note "check only: nothing was changed. Re-run with --apply to provision."; exit 0; }

# 3. provision -------------------------------------------------------------------------------------------------------------
PID_BEFORE=$(systemctl show cue -p MainPID --value 2>/dev/null || echo 0)
note "wiping signatures and creating GPT"
for x in $(lsblk -nr -o PATH "$DEV" | tac); do wipefs --all --force "$x"; done
parted --script --align optimal "$DEV" mklabel gpt mkpart "$LABEL" ext4 1MiB 100%
udevadm settle
PART=$(lsblk -nr -o PATH,TYPE "$DEV" | awk '$2=="part"{print $1}' | head -1); [ -n "$PART" ] || die "partition was not created"
note "formatting $PART as ext4 label $LABEL (1% reserved blocks)"
mkfs.ext4 -q -L "$LABEL" -m 1 "$PART"
udevadm settle
UUID=$(blkid -s UUID -o value "$PART"); [ -n "$UUID" ] || die "no filesystem UUID"

# 4. mount point: an immutable empty directory, so nothing can write into the primary filesystem when the mount is absent ------
mkdir -p "$MOUNTPOINT"
if ! findmnt -n "$MOUNTPOINT" >/dev/null; then
  [ -z "$(ls -A "$MOUNTPOINT")" ] || die "$MOUNTPOINT is not empty while unmounted; refusing to hide data"
  chattr +i "$MOUNTPOINT"
fi
if ! grep -q "UUID=$UUID " /etc/fstab; then
  cp -p /etc/fstab "/etc/fstab.cue-$(date +%Y%m%d%H%M%S).bak"
  printf 'UUID=%s %s ext4 noatime,nodev,nosuid,nofail,x-systemd.device-timeout=10s,x-systemd.mount-timeout=10s 0 0\n' "$UUID" "$MOUNTPOINT" >> /etc/fstab
fi
systemctl daemon-reload
mount "$MOUNTPOINT"

# 5. ownership and the three logical areas (ADR 0044) ----------------------------------------------------------------------
chown "$SERVICE_USER:$SERVICE_USER" "$MOUNTPOINT"; chmod 0750 "$MOUNTPOINT"
for a in durable resources disposable; do install -d -o "$SERVICE_USER" -g "$SERVICE_USER" -m 0750 "$MOUNTPOINT/$a"; done

# 6. validation ------------------------------------------------------------------------------------------------------------
note "validation"
[ "$(findmnt -n -o UUID "$MOUNTPOINT")" = "$UUID" ] || die "mounted filesystem is not the new one"
runuser -u "$SERVICE_USER" -- sh -c "touch '$MOUNTPOINT/disposable/.w' && rm '$MOUNTPOINT/disposable/.w'" || die "cue cannot write"
lsattr -d "$MOUNTPOINT" >/dev/null
fstrim -v "$MOUNTPOINT" || echo "WARNING: fstrim failed"
findmnt -o TARGET,SOURCE,FSTYPE,OPTIONS,SIZE,USED,AVAIL "$MOUNTPOINT"
echo "fstrim.timer: $(systemctl is-enabled fstrim.timer 2>&1) / $(systemctl is-active fstrim.timer 2>&1)"
PID_AFTER=$(systemctl show cue -p MainPID --value 2>/dev/null || echo 0)
[ "$PID_BEFORE" = "$PID_AFTER" ] && note "cue.service untouched (MainPID $PID_AFTER, $(systemctl is-active cue))" || echo "WARNING: cue MainPID changed"
note "done: filesystem UUID is recorded in /etc/fstab only; record it as creative.filesystem_uuid in the optional /etc/cue/storage.yaml"
