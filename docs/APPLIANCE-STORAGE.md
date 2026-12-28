# Appliance storage: two SSDs, provisioning, recovery and troubleshooting (ADR 0044)

Status: contract Accepted (owner, 2026-12-28); software foundation implemented and simulated-tested; **provisioning of the second SSD: see section 5** (a dated record, never an assumption). Nothing here changes the playback path, the USB cache, the store or the deployed Cue runtime.

## 1. Measured hardware (real facts, separate from software limits)

| | Primary | Secondary |
|---|---|---|
| Model | LITEON LCS-128M6S, 128 GB, SATA | LITEON LCS-256L9S-11, 256 GB, SATA |
| Measured capacity | 119.2 GiB (EFI 976 MiB vfat, root 112.1 GiB ext4, swap 6.2 GiB) | 238.5 GiB (256,060,514,304 bytes) |
| Role | Debian, Cue, the store, the USB cache, builds, receipts, logs | Optional creative workspace |
| State found 2026-12-28 | In service; root 110 GiB, 2.8 GiB used | Not mounted, not held; DOS partition table with one LVM2 physical-volume partition; contents not inspected (no privileged access) |

Both report TRIM support; `fstrim.timer` (weekly) was already enabled and covers the new mount once it is in `/etc/fstab`. **Serial numbers are not recorded in Git**; the provisioning script takes the target serial as an argument. Software limits (reserves, ceilings, thresholds) are independent of these capacities and are never derived from them.

## 2. Layout and responsibilities

| Mount | Filesystem | Holds |
|---|---|---|
| `/` (primary) | ext4 | the system, `/opt/cue`, `/etc/cue`, `/var/lib/cue` (store, USB cache, state), logs |
| `/srv/cue/creative` | ext4, label `CUE-CREATIVE`, one GPT partition, `noatime,nodev,nosuid,nofail`, bounded device and mount timeouts | `durable/` (operator-retained unpublished creative material: never disposable), `resources/` (reinstallable instrument, SF2/SFZ, synthesis and model resources), `disposable/` (renders, caches, scratch: appliance-managed) |

Owner `cue:cue`, mode `0750`. `noexec` is deliberately not set (future engines may need to execute from `resources/`). The mount point on the primary filesystem is an **immutable empty directory** while unmounted. Nothing is installed or created in the areas by this work.

## 3. Provisioning (destructive; fail-closed; repeatable)

Authorised by the owner on 2026-12-28 for the 256 GB SSD only, once it is positively identified. Run on the appliance, as an authorised maintainer, **outside a performance**, from a copy of `deployment/storage/provision-creative-ssd.sh`:

```sh
# 1. Check only (no root needed for the identity checks; prints what would be destroyed; changes nothing)
SERIAL=$(udevadm info -q property -n /dev/sdX | sed -n 's/^ID_SERIAL_SHORT=//p')     # identify the disk by serial yourself
./provision-creative-ssd.sh --serial "$SERIAL" --model LCS-256L9S --size-bytes 256060514304

# 2. Apply (root). Wipes signatures, creates GPT and one partition, formats ext4 CUE-CREATIVE, writes the UUID fstab entry,
#    makes the empty mount point immutable, mounts, creates the three areas, verifies, runs fstrim
sudo ./provision-creative-ssd.sh --serial "$SERIAL" --model LCS-256L9S --size-bytes 256060514304 --apply
```

The script selects the disk **only** by exact serial, then also requires the model substring and exact size, a non-removable, non-rotational ATA disk. It refuses (exit 2, nothing changed) when: the serial matches zero or several disks; the disk or a partition is mounted, swap, or held by device-mapper or md; `/`, `/boot/efi`, `/var/lib/cue`, `/opt/cue` or `/etc/cue` is backed by it; the mount point holds data while unmounted; or a `CUE-CREATIVE` filesystem already exists (reformatting needs an explicit `--reformat`). It never touches another disk, installs nothing, and neither restarts nor stops `cue.service` (it records `MainPID` before and after). Running it twice is safe: the second run refuses at the existing filesystem. Afterwards add the printed filesystem UUID to the optional `/etc/cue/storage.yaml` as `creative.filesystem_uuid` (see [CONFIGURATION-CONTRACT](CONFIGURATION-CONTRACT.md)); `/etc/cue/config.yaml` is not touched; the deployed runtime does not read it yet.

If an `lvm2` signature must be inspected before it is destroyed, install `lvm2` (not installed on the appliance) and run `sudo pvs; sudo lvs -a` first; the owner's authorisation does not require this.

## 4. Failure behaviour (design; hardware verification is A129)

- **Disk absent at boot:** `nofail` plus 10 s device and mount timeouts: no emergency mode, boot continues, `cue.service` has no dependency on the mount; creative storage is `absent`.
- **Mount absent:** writes to `/srv/cue/creative` fail (immutable empty directory) rather than filling the primary filesystem; the software never measures a non-mounted directory.
- **Wrong filesystem there:** refused by UUID.
- **Disk lost while running:** the next collector pass drops its reading and creative admission refuses; Cue Core is not restarted.
- **Full creative disk:** creative admission refuses at the creative reserve; performance is unaffected. **Full primary:** performance admission refuses; see [STORAGE](STORAGE.md).
- A future systemd unit for creative workloads must use `RequiresMountsFor=/srv/cue/creative` on itself, never on `cue.service`. A separate disk is not CPU, memory or I/O isolation (ADR 0025).

## 5. Provisioning record

| Date | Action | Result |
|---|---|---|
| 2026-12-28 | Read-only investigation as the unprivileged service-maintenance user (`lsblk`, `udevadm`, `findmnt`, `dpkg`, `systemctl`) | Disk identified unambiguously by model, serial, capacity and ATA port; not mounted, not swap, no device-mapper nodes, no md; root, EFI and swap are on the other disk; no changes made |
| 2026-12-28 | `--check` run of the provisioning script on the appliance | Target matched; contents listed (DOS table, one LVM2 partition); **nothing changed**. The script was left in `/tmp` on the appliance (not installed, not executed with `--apply`) |
| (superseded) | `--apply` | **NOT RUN at that point.** The appliance user has no passwordless sudo, so the agent could not perform any privileged step. The owner (or an authorised maintainer) runs section 3. Record the date, resulting UUID and validation output here when done. |
| 2026-12-28 | Owner-run follow-up checks | `sudo -u cue touch` and `rm` in `disposable/` succeeded (the unprivileged service user can write). `fstrim -v /srv/cue/creative` ran without error and reported 0 B trimmed (expected on a freshly formatted filesystem; it shows the command works, not that discard reclaims space). `lsattr -d` on the mounted root shows no immutable flag, which is expected: the flag is on the underlying mount-point directory and is hidden while a filesystem is mounted, so it remains unverified until an unmount. |
| 2026-12-28 | Owner decision | The recorded evidence is sufficient for A129 and no further appliance tests are required. Boot with and without the disk, the immutable mount point, and USB, audio and HID after provisioning were not performed; they are accepted as risk and remain NOT RUN, not passed. |
| 2026-12-28 | `--apply` run with sudo by the owner (the agent has no privileged access; the script's own output was not seen by the agent) | Independently re-checked afterwards, read-only and unprivileged: `sdb` is GPT with one 238.5 GiB ext4 partition labelled `CUE-CREATIVE`, mounted at `/srv/cue/creative` (`rw,nosuid,nodev,noatime`); `/etc/fstab` has one UUID-based entry with `nofail` and 10 s device and mount timeouts (backup `/etc/fstab.cue-<timestamp>.bak` exists); `srv-cue-creative.mount` active; 234 GiB size, 232 GiB available; the mount root is `cue:cue` 0750 with four entries (three areas plus `lost+found`; contents not listable by the maintenance user, as designed); `fstrim.timer` enabled; primary disk partitions and mounts unchanged (sda1-3, root 3 % used); `cue.service` still active with MainPID 690, 0 restarts, same start time as before, `cue-display.service` active. The filesystem UUID is held in the appliance's `/etc/fstab` and is deliberately not recorded in Git. **Not verified by the agent:** the immutable flag on the unmounted mount point (needs an unmount), the service-user write test (only the owner's run), `fstrim` output, boot with and without the disk, USB discovery, audio, HID. |

## 6. Recovery and troubleshooting

| Symptom | Check | Action |
|---|---|---|
| Creative storage shows unavailable | `findmnt /srv/cue/creative`; `lsblk -f` | If unmounted, `sudo mount /srv/cue/creative`; an unmounted state is safe and does not affect performance |
| Reported unsafe / identity mismatch | `findmnt -o UUID /srv/cue/creative` against `creative.filesystem_uuid` in `/etc/cue/storage.yaml` | A different filesystem is mounted: do not use it; correct the fstab entry or the configuration deliberately |
| Boot waited about 10 s | `journalctl -b -u srv-cue-creative.mount` | Disk absent or failing (`smartctl -a`); the appliance continued normally |
| Filesystem errors | `dmesg`, `sudo umount /srv/cue/creative && sudo e2fsck -f /dev/disk/by-uuid/<uuid>` | Check offline, never during a performance; creative material is operator-retained, so keep the disk until verified |
| Restoring the pre-provisioning fstab | `/etc/fstab.cue-<timestamp>.bak` | Copy back and `systemctl daemon-reload`; the disk stays formatted |
| Remove creative storage | delete `/etc/cue/storage.yaml` | Back to a single-SSD installation; nothing on the primary changes |

A same-appliance copy of creative or retained material is **not** a backup: use the USB backup and export workflow ([BACKUP-AND-RESTORE](BACKUP-AND-RESTORE.md)).
