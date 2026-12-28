# Appliance storage: two SSDs, provisioning, recovery and troubleshooting (ADR 0044)

Status: contract and implementation decisions Accepted (owner, 2026-12-28; ADR 0044); software foundation implemented and simulated-tested; **the second SSD was provisioned by the owner on 2026-12-28 and partially verified: see section 5**. Nothing here changes the playback path, the USB cache, the store or the deployed Cue runtime.

## 1. Measured hardware (real facts, separate from software limits)

| | Primary | Secondary |
|---|---|---|
| Model | LITEON LCS-128M6S, 128 GB, SATA | LITEON LCS-256L9S-11, 256 GB, SATA |
| Measured capacity | 119.2 GiB (EFI 976 MiB vfat, root 112.1 GiB ext4, swap 6.2 GiB) | 238.5 GiB (256,060,514,304 bytes) |
| Role | Debian, Cue, the store, the USB cache, builds, receipts, logs | Optional creative workspace |
| State | In service; root 110 GiB, 2.8 GiB used | Before provisioning: DOS table with one LVM2 partition (contents not inspected). Now: GPT, ext4 `CUE-CREATIVE`, mounted, 232 GiB available |

Both report TRIM support; `fstrim.timer` (weekly) was already enabled and covers the new mount once it is in `/etc/fstab`. **Serial numbers are not recorded in Git**; the provisioning script takes the target serial as an argument. Software limits (reserves, ceilings, thresholds) are independent of these capacities and are never derived from them.

## 2. Layout and responsibilities

| Mount | Filesystem | Holds |
|---|---|---|
| `/` (primary) | ext4 | the system, `/opt/cue`, `/etc/cue`, `/var/lib/cue` (store, USB cache, state), logs |
| `/srv/cue/creative` | ext4, label `CUE-CREATIVE`, one GPT partition, `noatime,nodev,nosuid,nofail`, bounded device and mount timeouts | `durable/` (operator-retained unpublished creative material: never disposable), `resources/` (reinstallable instrument, SF2/SFZ, synthesis and model resources), `disposable/` (renders, caches, scratch: appliance-managed) |

Owner `cue:cue`, mode `0750`. `noexec` is deliberately not set (future engines may need to execute from `resources/`). The mount point on the primary filesystem is an **immutable empty directory** while unmounted. Nothing is installed or created in the areas by this work.

## 3. Provisioning tool (destructive on a fresh disk only; fail-closed; no reformat option)

`deployment/storage/provision_creative_ssd.py` (Python 3 standard library; root is needed only for `--apply` and `--repair`). The owner authorised the destructive provisioning of the 256 GB SSD on 2026-12-28 and it was performed (section 5); the tool below is the remediated form (PR 34 review F01) and has **not** been used to format anything: the first version was a shell script, replaced because its mount-point checks ran after destructive steps. Nothing in this section changes the running appliance.

```sh
# 1. Check only (no root needed for most facts; prints the plan and what would be destroyed; changes nothing)
./provision_creative_ssd.py --serial "$SERIAL" --model LCS-256L9S --size-bytes 256060514304
# 2. Fresh disk only (root): wipes the whole disk, GPT + one partition, ext4 label CUE-CREATIVE, UUID mount
sudo ./provision_creative_ssd.py --serial "$SERIAL" --model LCS-256L9S --size-bytes 256060514304 --apply
# 3. Existing CUE-CREATIVE (root): fix fstab, mount point protection and mount; never erases anything
sudo ./provision_creative_ssd.py --serial "$SERIAL" --model LCS-256L9S --size-bytes 256060514304 --repair
```

Sequence: **discover** (block devices, `/proc/self/mountinfo`, swap, sysfs holders, fstab, the mount point, the service account), **validate**, **plan**, **refuse**, then **apply** (prepare the empty mount point and the planned fstab text, re-validate the target, wipe, partition, format with a UUID chosen beforehand, back up and atomically replace fstab, mount), **verify** (exactly one mount at the mount point; it is the new partition of the target disk, ext4, planned UUID and label, not the primary filesystem, not a symbolic link), **configure** (ownership and the three areas, only through a directory descriptor whose device was verified), **final checks** (ownership and modes, service-user write, `fstrim`, `fstrim.timer`, `cue.service` MainPID unchanged).

Refusals (exit 2, no change; an unknown fact is a refusal): the serial matches no or several disks; model, size, solid-state, non-removable or internal-ATA topology differ; the disk or a partition is mounted, swap or held by device-mapper, LVM or RAID; `/`, `/boot`, `/boot/efi`, `/var/lib/cue`, `/opt/cue` or `/etc/cue` is backed by it (resolved to physical disks, including volumes spanning disks); a `CUE-CREATIVE` label exists elsewhere; the mount point or a parent is a symbolic link, is not a directory, is not empty, or is already a mount; the fstab does not verify or has any entry for the mount point or for a device of the target; a required command or the `cue` account is missing; the disk identity changes between discovery and the destructive step; a `CUE-CREATIVE` filesystem (any letter case) sits on the whole disk, on a non-ext4 partition, twice, or in any nested or unsupported layout (it is preserved and reported, never wiped, whatever its layout). Devices are identified by device numbers, never by `/dev` names, **and a device number or path is never accepted as proof that the disk is still the authorised one**.

**Physical identity through the destructive stages.** The authorised target is fixed at discovery by serial, model, size, ATA topology and device number (the *immutable* identity; the partition table, the partitions and the filesystem signature are *expected* to change and are not compared). Immediately before signature removal, before partition-table creation, before filesystem creation, before the verification of the new filesystem and before any configuration change the tool re-establishes that the disk with that serial is still the same physical disk, that no other disk carries the serial, that the device number is held by that serial, and that nothing of the target is mounted, swap, held, unexpectedly partitioned or already labelled `CUE-CREATIVE`. The new partition must be listed under the authorised disk, be its only partition and resolve to it as its only physical backing, and the filesystem is called valid only after it is seen as the planned ext4 label and UUID. **Immediately before `mkfs`** the exact partition set is required, not merely the absence of unexpected ones: the expected partition must exist as the only partition of the authorised disk, with the same device number and path, resolve to that disk as its only physical backing, and be neither mounted, swap, held nor labelled `CUE-CREATIVE`; `mkfs` is then run on the path of that just-validated partition, never on an earlier one. A missing, contradictory or unresolvable fact refuses before `mkfs` (`TARGET_CHANGED` or the specific stable code), without claiming that filesystem creation started. If identity is changed or unknown the tool stops (exit 2, `TARGET_CHANGED`), makes no further destructive call, selects no other disk, reports success never, and lists the stages that really completed. Limits: this is the identity the kernel and udev report between steps; hardware swapped or a serial spoofed inside one external command, or a privileged actor racing the tool, cannot be excluded.

**Failure reporting.** Every outcome lists the stages that completed: mount point prepared, signatures removed, partition table and partition created, filesystem created and verified, configuration complete, then the final verification. The state is described by stage and `--repair` is offered **only once a verified filesystem exists**: a failure before partitioning completes says the disk holds no filesystem (safe next action: check mode, then `--apply` again, which re-verifies the disk); a failure during or after `mkfs` that cannot be verified says that no valid ext4 filesystem is established and offers no repair; a failure after the verified filesystem leaves **a valid, empty ext4 filesystem labelled `CUE-CREATIVE`, the primary disk untouched, and fstab either replaced atomically or not at all** (the original is kept as `/etc/fstab.cue-<timestamp>.bak`), and `--repair` finishes the configuration without erasing. A run that is refused after the mount point was prepared leaves only that empty, protected directory.

Read-only diagnostic: `deployment/storage/check_creative_storage.py` (run it as the service user, because the creative root is 0750 `cue:cue`). The optional `/etc/cue/storage.yaml` is described in [CONFIGURATION-CONTRACT](CONFIGURATION-CONTRACT.md). The serial number is an argument and is never stored in Git.

## 4. Failure behaviour (design; hardware verification is A129)

- **Disk absent at boot:** `nofail` plus 10 s device and mount timeouts: no emergency mode, boot continues, `cue.service` has no dependency on the mount; creative storage is `absent`.
- **Mount absent:** writes to `/srv/cue/creative` fail (immutable empty directory) rather than filling the primary filesystem; the software never reads a non-mounted directory as creative capacity.
- **Wrong filesystem there:** refused by UUID; unreadable or unidentifiable is `unsafe`.
- **Disk lost while running:** the next collector pass removes its reading and creative admission refuses; existing reservations stay on the creative ledger and settle there; Cue Core is not restarted. A fresh reading is not permission to write: a future writer revalidates at its write boundaries.
- **Full creative disk:** creative admission refuses at the creative reserve; performance is unaffected. **Full primary:** performance admission refuses; see [STORAGE](STORAGE.md).
- **No automatic fallback:** creative work never uses primary storage when the creative disk is absent.
- A future systemd unit for creative workloads must use `RequiresMountsFor=/srv/cue/creative` on itself, never on `cue.service`. A separate disk is not CPU, memory or I/O isolation (ADR 0025).

## 5. Provisioning and verification record

Evidence classes are kept apart: **owner-performed** (privileged), **real hardware, read-only** (the agent, unprivileged), **simulated** (tests; no hardware), **NOT RUN**.

| Date | Class | Action | Result |
|---|---|---|---|
| 2026-12-28 | real, read-only | Investigation as the unprivileged maintenance user | Disk identified by model, serial, capacity and ATA port; unmounted, no holders, DOS table with one LVM2 partition (contents not inspected). Root, EFI and swap on the other disk. |
| 2026-12-28 | owner-performed | First version of the tool (shell) applied with sudo | Result re-checked below. The tool's own output was not seen by the agent. |
| 2026-12-28 | real, read-only | Re-check after provisioning | `sdb` GPT with one 238.5 GiB ext4 partition labelled `CUE-CREATIVE`, mounted at `/srv/cue/creative` (`rw,nosuid,nodev,noatime`, systemd mount unit active with the 10 s bounds), one UUID-based fstab entry with `nofail`, backup of the original fstab present, 234 GiB size and 232 GiB available, mount root `cue:cue` 0750; primary partitions and mounts unchanged; `cue.service` MainPID 690, 0 restarts, started 17:10:24, `cue-display.service` active; `fstrim.timer` enabled (next run Mon 2027-01-04). The Cue runtime is `a37908f`. |
| 2026-12-28 | owner-performed | Service-user write and `fstrim` | `sudo -u cue touch`/`rm` in `disposable/` succeeded; `fstrim -v` ran without error, 0 B trimmed (fresh filesystem). |
| 2026-12-28 | real, read-only | PR 34 remediation: the remediated tool run against the real appliance (check, then `--apply` and `--repair`, all as an unprivileged user) | Mode "existing", findings "none (correctly configured)"; `--apply` and `--repair` refused (not root) with no change. This run found and fixed a defect in the tool's `findmnt --verify` handling. Nothing was formatted or modified. |
| 2026-12-28 | real input, simulated runtime | Real `lsblk --json` output of the appliance fed to the repository's `parse_lsblk` | Only the USB DataTraveler partition is a setlist source; neither `sda` nor `sdb` (both `sata`) is. The deployed runtime itself was not exercised. |
| 2026-12-28 | simulated | `tests/test_storage_provisioning.py`, `tests/test_storage_domains.py` | See [ACCEPTANCE](ACCEPTANCE.md); no hardware evidence. |
| 2026-12-28 | owner-performed | `/etc/cue/storage.yaml` created | Present as `root:cue` 0640, 142 bytes (content not readable by the agent; its size matches the template of section 7). `config.yaml` untouched; the runtime `a37908f` ignores the file. |
| 2026-12-28 | real, read-only | PR 34 second remediation: state re-read after the code changes (no deployment, no restart) | `/opt/cue/VERSION` still `a37908f`; `cue.service` MainPID 690, 0 restarts, `cue.service` and `cue-display.service` active; `sda` unchanged (EFI, root ext4, swap); `sdb` one 238.5 GiB ext4 partition labelled `CUE-CREATIVE` mounted at `/srv/cue/creative` (`rw,nosuid,nodev,noatime`); `storage.yaml` `root:cue` 0640, `config.yaml` unchanged; the diagnostic's `available` state already shows the configured UUID matched the mounted filesystem and its capacity (250.9 GB) differs from the primary's (117.9 GB), so the two identities differ. Neither SSD was formatted, repartitioned or written by the agent; the revised tool was NOT run with `--apply` or `--repair` anywhere (simulated adapter tests only). |
| 2026-12-28 | owner-performed, real host | `check_creative_storage.py` run as `cue` from a staged copy of the new modules in `/tmp` (not `/opt/cue`; nothing activated) | The settings validated; creative state `available`, generation 1, no reason; creative capacity 250,903,556,096 bytes with 237,586,632,704 available (the filesystem's own reserved blocks account for the difference), reserve 10,737,418,240, level NORMAL, 0 % used; performance capacity 117,910,323,200, available 92,790,882,304, reserve 16,106,127,360, 2.5 % used, NORMAL; no pending or unresolved accounting; no combined percentage. This is the first real-host evidence of the identity-bound measurement. |
| not performed | NOT RUN | Boot with the disk present, boot or degraded operation without it, immutable mount point (needs an unmount), audio playback, HID, USB discovery of the live runtime, the unmounted-disk case of the real-host measurement | The owner accepted the earlier evidence as sufficient for A129 on 2026-12-28 (accepted risk, not passed); the PR 34 remediation did not change that. |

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

## 7. Settings file (owner action, needs root)

`/etc/cue/storage.yaml` was created by the owner on 2026-12-28 and validated with the diagnostic (section 5). Before that it did not exist. The runtime `a37908f` ignores it, and `config.yaml` is not touched. Create it with the filesystem UUID read from the appliance (the UUID is not stored in Git):

```sh
UUID=$(lsblk -no UUID /dev/disk/by-label/CUE-CREATIVE)
printf 'creative:\n  directory: /srv/cue/creative\n  filesystem_uuid: %s\n  reserve_bytes: 10737418240\n  shared: false\n' "$UUID" \
  | sudo install -o root -g cue -m 0640 /dev/stdin /etc/cue/storage.yaml
```

Optionally verify it with the diagnostic (read-only, as the service user): `sudo -u cue python3 check_creative_storage.py` from a checkout or a staged copy of `cue/` (it does not touch `/opt/cue`).
