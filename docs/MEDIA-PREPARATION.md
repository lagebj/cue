# Removable backup media: discovery, preparation and the privilege boundary (V4.3; ADR 0042 Proposed)

Status: **implemented as software and tested with simulated media and a mocked privileged runner only.** ADR [0042](adr/0042-removable-backup-media-preparation-and-privilege-boundary.md) (the privilege mechanism) is **Proposed**; the product requirement is owner-approved (2026-12-27). Nothing here is hardware evidence, nothing is installed on the appliance and no real device was formatted, repartitioned or written during development. Code: `cue/media/`. Tests: `tests/test_media_model.py`, `tests/test_media_prepare.py`, `tests/test_media_helper.py`. Scenarios: `features/v2/media-preparation.feature`.

Archive creation, verification and restoration (ADR 0037) do **not** depend on this capability: they work on any compatible, already formatted medium (FAT32, exFAT, NTFS, ext4) with or without a Cue marker.

## Architecture

| Part | Module | Privilege | Role |
|---|---|---|---|
| Facts | `facts.py` | none, read-only | `/sys`, `/proc/self/mountinfo` (major:minor, resolved through partition parents and device-mapper/md slaves), `/proc/swaps`, kernel instance numbers (`diskseq`, `dev`), a read-only look at superblocks and at a mounted root; no write, no command. Anything unreadable flags the device unreadable (never safe) |
| Observation | `system.py` | none | `LinuxMediaSystem` (real, read-only; public API `scan`, `find` only) and `FakeMediaSystem` (tests) |
| Classification | `model.py` | none | `classify(RawDevice) -> MediaDescriptor`, roles, refusal codes, marker, topology revision |
| Management | `prepare.py` | none | `MediaManager`: two-stage confirmation, state machine, busy registry, `resolve_target`, `safe_removal_status` |
| Naming | `naming.py` | none | `archive_name` |
| Helper | `helper.py` | **root, separate process** | `prepare_backup_media` plus `PrivilegedPreparer` (client) and `MockPreparer` (test double) |

Controllers see only `MediaDescriptor.public_view()`: an opaque `media_id`, role, capacity, filesystem family, label, state, eligibility and refusal reasons. Never a path, kernel name, serial, hash or manifest. `media_id` is `m-` plus a hash of the hardware identity and capacity, never of a `/dev` path.

## Roles

| Role | Meaning | Behaviour |
|---|---|---|
| `setlist` | audio files in the root, no valid marker | ordinary read-only V1 import only; never a backup target; never prepared while it is the active import source |
| `prepared_backup` | valid Cue marker on a supported filesystem | available for explicit backup and restore; never triggers import; keeps its archives |
| `unprepared` | readable supported filesystem, no valid marker (or a malformed one) | offered for explicit preparation when eligible; usable as a target only if it already holds valid archives |
| `damaged_or_unsupported` | no recognisable filesystem, or a **newer** marker | reported; destructive preparation offered only when the device itself is eligible; never repaired or formatted automatically |
| `protected` | boot, internal, store, system, swap, LVM, RAID, dependent device | refused, whatever its marker or label says |
| `unknown` | identity or topology cannot be established | refused |

Role and eligibility are separate facts. The marker, a label, USB transport or the removable flag each grant nothing.

## Eligibility and protection (fail closed)

A device may be prepared only if it is a USB device with an established, unique hardware identity (`usb:<vid>:<pid>:<serial>`; no serial or a serial shared by two devices means no identity) and **none** of: `BOOT_DEVICE`, `INTERNAL_DISK`/`NOT_USB`, `STORE_DEVICE` (the disk, or its LVM/RAID backing disks, holding the durable store), `SYSTEM_MOUNT` (a partition mounted outside `/media`, `/run/media`, `/mnt`, `/run/cue-media`), `SWAP_ACTIVE`, `LVM_MEMBER`, `RAID_MEMBER`, `DEPENDENT_DEVICE` (device-mapper or md holders), `IDENTITY_AMBIGUOUS`, `TOPOLOGY_UNREADABLE` (including: `/` cannot be mapped to a disk), `NO_CAPACITY`, `IMPORT_SOURCE` (active setlist import), `IN_TRANSACTION` (claimed by a backup, restore or another transaction). The whole physical disk and its child partitions and holders are examined. The helper repeats the protections from its own reading of the kernel, plus protection of the disks that hold the paths named in its **root-owned configuration** (`/etc/cue/media-helper.json`: `store_paths`, `import_roots`; never part of a request) and of any disk with a mount under an import root. `INSTANCE_UNKNOWN` (no kernel disk sequence or device number) is a protection too.

## Marker

`.cue-backup-media` at the volume root, ASCII JSON, at most 1024 bytes, exactly these keys:

```json
{"format":1,"kind":"cue-backup-media","media":"<uuid4>","prepared":"2026-12-27"}
```

`media` is the identity of the **preparation** (generated), `prepared` is informational and `null` when the clock is not trustworthy (before 2024 or after 2100 counts as untrustworthy). Duplicate keys, extra keys, other types or an oversize file are *malformed*; `format` greater than 1 is *newer* (reported, preserved, never interpreted). The marker is not the device identity and is not authority: copying it to another stick proves nothing.

## Layout choice

GPT with one Microsoft basic-data partition spanning the device, formatted exFAT, label `CUE_BACKUP`. Rationale: exFAT has no 4 GiB file limit and is read and written by Windows, macOS and Linux; one partition keeps the operator model trivial; GPT covers sticks of any size and is read by all three systems. No choices are exposed (filesystem, scheme, label, allocation unit). A backup chunk is at most 1 GiB (ADR 0037) so existing FAT32 media remains usable.

## States

`available_for_preparation`, `preparing`, `verifying`, `ready_for_backup`, `preparation_refused`, `preparation_failed`, `interrupted`, `device_removed`. No progress percentages are invented. A device is `ready_for_backup` only after the manager re-observes it as exFAT, labelled `CUE_BACKUP`, with a valid marker carrying the generated media identity; a helper that claims success without that evidence is `preparation_failed` (`VERIFICATION_FAILED`).

## Workflow and confirmation

1. `begin(media_id, session, epoch)`: stage 1, the erase warning, a single-use token. Nothing changes.
2. `confirm(token, session, epoch)`: stage 2, the action **Erase and prepare** against the exact identified device (capacity, filesystem, label), a new single-use token.
3. `execute(token, session, epoch)`: revalidates identity, topology revision and protection, claims the device, records an attempt journal, calls the helper, verifies, settles.

Both stages require MANAGEMENT and an idle appliance (`idle=` supplied by the caller from the mode and playback state). Tokens are random, single use, bounded (8 outstanding, oldest voided) and bound to hardware identity, topology revision, session, control epoch and the operation. A mismatch voids the token. Removal, replacement (also at the same kernel name), a layout or mount change, an import or transaction claim, or `invalidate(session=…, below_epoch=…, media_id=…)` voids authority. A replacement device never inherits a confirmation.

Nothing formats on insertion, recognition, export failure or restart. Preparing never starts a backup.

## Failure honesty

| Outcome | Result | Former content |
|---|---|---|
| Refusal before mutation (protection, stale confirmation, not idle, no privilege, missing utility, helper unreachable, journal unwritable) | `MediaRefused` or `preparation_refused` | preserved |
| Cancellation before `execute` | token voided | preserved |
| Failure, removal or lost helper connection after the helper started | `preparation_failed`, `device_removed` or `interrupted` | **not promised** |
| Verification failure | `preparation_failed` | not promised |
| Success | `ready_for_backup` | erased (formatting, **not** secure erasure) |

An attempt journal (`<dir>/<media_id>.json`, content `{"state": ...}` only) is written before the helper is called. After a restart a leftover entry makes the device report `interrupted`. It carries nothing that could resume work; only an explicit new two-stage preparation, or `acknowledge()`, changes it.

## Privilege mechanism and threat model

Specified in ADR 0042. In short: Cue Core is never root; a one-shot root helper is started per request by a `0600` Unix socket owned by the Cue user (systemd socket activation, `Accept=yes`); the request has seven fixed fields (operation, hardware identity, capacity, generated media UUID, date, **kernel disk sequence, device number**) and no path or command; the helper re-derives eligibility from `/sys` and `/proc`, binds the destructive work to the confirmed device *instance* (below), uses only allow-listed argument vectors without a shell, refuses before mutation without privilege, utilities or configuration, and logs one bounded line per step.

**Device-instance binding.** `/dev/sdb` is not an identity. The confirmation, the plan and the helper request carry the kernel's disk sequence number (`/sys/block/<n>/diskseq`, never reused during a boot) and the device number. The helper requires exactly one device matching identity, capacity, `diskseq` and `devt` together; a missing `diskseq`, an unreadable or duplicated identity (identical or missing serial) or any unreadable topology is a refusal, never a fallback. It opens the whole disk once through `/dev/disk/by-diskseq/<seq>`, verifies the **open descriptor** (`fstat` device number and the `BLKGETDISKSEQ` ioctl) and keeps it. Before **every** phase (admission, each unmount, wipe, partition, settle, layout, mkfs, mount, marker, fsck, sync, final) a fence re-reads the topology and requires the same instance, still eligible and unprotected, with the retained descriptor still alive; a failed fence ends the operation and nothing destructive runs afterwards (only the unmount of the helper's own private mountpoint). The wipe (head and tail of the disk) is written **through the retained descriptor**, so a pulled or replaced device cannot be written. The partition table is written **in-process through the same retained descriptor** (one 512-byte MBR, type `0x07`, from LBA 2048; disks over 2 TiB are refused), so `sfdisk` is no longer allow-listed or required. `mkfs.exfat`, `mount`, `fsck.exfat` and `umount` receive only `/dev/disk/by-diskseq/<seq>[-part<N>]` names (an allow-listed shape; a bare `/dev/sdX` is rejected by the guard) and each partition node is opened and checked against the disk sequence first. Remaining verify-to-exec window: see ADR 0042 residual risks.

Units to install by the operator (not installed by software, not part of any test):

```ini
# /etc/systemd/system/cue-media-helper.socket
[Socket]
ListenStream=/run/cue-media-helper.sock
SocketUser=cue
SocketMode=0600
Accept=yes
MaxConnections=2
[Install]
WantedBy=sockets.target

# /etc/systemd/system/cue-media-helper@.service
[Service]
ExecStart=/usr/bin/python3 -I -m cue.media.helper
StandardInput=socket
StandardOutput=socket
StandardError=journal
User=root
NoNewPrivileges=yes
PrivateNetwork=yes
ProtectHome=yes
RestrictAddressFamilies=AF_UNIX
MemoryMax=128M
TimeoutStartSec=900
```

Root-owned configuration (also operator-installed; `root:root`, not group/world writable, otherwise the helper refuses everything): `/etc/cue/media-helper.json` = `{"store_paths": ["<durable store>", "<cache>"], "import_roots": ["<setlist import mount root>"]}` with at least one store path.

Required utilities: `umount`, `mount`, `udevadm`, `mkfs.exfat`, `fsck.exfat` (exfatprogs), `sync`. Mounting prepared media for backup reuses the appliance's existing USB mounting; this subsystem does not mount backup media for Core.

## Backup targets, busy registry, safe removal

`MediaManager.resolve_target(media_id, owner)` returns a `BackupTarget` (`root` for the archive writer only, `media_id`, `label`, `capacity_bytes`, `max_file_bytes` (4 GiB − 1 for FAT32, 2 GiB − 1 for FAT16, otherwise none), `writable`, `free_bytes()` measured from the medium, `still_present()` revalidating hardware identity, mount and layout, `release(synced=…)`) and claims the medium: it then cannot be prepared, imported from or claimed by another transaction. A setlist stick, a protected device, unprepared media without archives, unmounted media and a missing device are refused with stable codes. `safe_removal_status` is **fail closed**: a device whose topology or mount inventory could not be read, whose identity is ambiguous, whose instance cannot be told apart, or which is protected or an import source is `unknown`, never safe, because a missing mount root is not evidence of an unmounted filesystem; every partition's mounts are considered, not only the primary. It reports `in_use`, `mounted`, `synchronised` (flushed, still mounted: NOT safe), `safe_to_remove` (the confirmed filesystem is no longer mounted), `absent` (nothing is claimed) or `unknown` (a sync or release failed, or the medium changed since): it never claims safety it cannot establish. The synchronised record holds the ORIGINAL confirmed instance, layout and mount root. Cue Core holds no mount privilege (`can_unmount()` is false on Linux), so on the deployed class the status ends at `synchronised` and the response says the release capability is unavailable.

**Anchoring and uses (PR 30, F04).** `resolve_target(media_id, owner, write=False)` opens the confirmed volume's root once (`O_DIRECTORY|O_NOFOLLOW`), proves it is the mount root of exactly this device (`MediaSystem.verify_volume`: the descriptor's device differs from its parent's and equals the partition's kernel device number from sysfs; an unknown answer is a refusal) and returns a `BackupTarget` whose `root` is `/proc/self/fd/N`. A disconnected or replaced volume therefore cannot redirect a write to the appliance's own disk. `still_present(fresh=True)` re-proves identity, layout and mount; once lost it stays lost. `write=True` refuses read-only media (`MEDIA_READ_ONLY`). `public_view()['uses']` distinguishes `read`, `restore`, `backup`, `prepare` and `release`; a read-only medium is a restore source, never a backup destination. `BackupTarget.sync()` is `syncfs` on the held volume and `release(synced=True)` records "synchronised" only when the kernel confirmed it. A backup also synchronises the whole volume and re-proves its identity before any evidence is written.

## Kernel binding and the enforced gate (PR 30 round 2, R01 and R02)

**Confirmation chain (R01).** The confirmation context (media identity, `diskseq`, `devt`, capacity, topology revision, operation) is
built by the server, bound into both confirmation tokens, passed unchanged through `prepare_confirmed`, `stage_prepare`, the manager's
token, the job and the helper request. Fresh discovery only validates it. Replacement at any handoff is `MEDIA_CHANGED`/`DEVICE_REPLACED`
and nothing privileged runs (`tests/test_backup_prepare_binding.py`).

**What each utility does, and what is therefore guaranteed (R02).** A `/dev/disk/by-diskseq/<seq>` name is a path, not a handle; the
helper keeps one open descriptor on the whole disk and verifies it with `BLKGETDISKSEQ`.

| Step | Mechanism | Established by |
|---|---|---|
| Wipe (head/tail), MBR | written **through the retained descriptor**; no path is opened | implementation (tested with a fake handle that cannot write a replaced instance) |
| Fence before each phase | topology re-read; same instance, eligible, unprotected, descriptor alive; `unmounted=True` required at layout, mkfs and mount | implementation |
| Disk minor reserved while the descriptor is open | the kernel does not hand the minor to a replacement while it is open | **platform behaviour**, not tested here |
| `mkfs.exfat`, `mount`, `fsck.exfat` open their by-diskseq node **by path** | a replacement between a fence and the utility's `open` is **detected at the next fence**, not prevented | platform behaviour + qualification Q14 to Q16 |
| Marker | `RealFs.write_marker`: private mountpoint opened `O_NOFOLLOW|O_DIRECTORY`, `st_dev` equal to the confirmed partition's and different from the parent's, then `write_marker_at` with `O_EXCL|O_NOFOLLOW` and `dir_fd`, short writes looped | implementation (real directories); the mount itself is qualification Q17 |
| Private mountpoint | must be a real directory owned by the helper's uid, mode without group/other bits, and so must its parent | implementation |

No container capability exists to verify mkfs/mount re-open behaviour (no exfatprogs, loop devices or root). The conclusion is
deliberately conservative: **the destructive path stays disabled until that is qualified on the appliance.**

**The gate is enforced code, not a runbook.** `cue.media.helper.QUALIFICATION` is `None` in this release. The destructive path opens
only if that constant is not `None` *and* the root-owned helper configuration carries the same token (`MECHANISM_ID`,
`retained-descriptor-1`); a request, an environment variable or the configuration alone cannot open it. Otherwise the helper answers
`MECHANISM_NOT_QUALIFIED` before probing anything. The Cue-side `PrivilegedPreparer` is disabled by default, `preparation_enabled()` is
false, the preflight answers `PRIVILEGE_UNAVAILABLE`, and the media view reports `preparation.available: false`. Opening the gate is a
reviewed code change made after Q14 to Q18 pass, never a deployment setting. `tests/test_media_gate.py`.

## Preparing backup media outside the appliance (the supported workflow while appliance-side formatting is disabled)

Appliance-side formatting is **disabled in code** (`QUALIFICATION = None`; owner decision, PR 30 round 3) until it is qualified on
hardware. Backup media is therefore prepared on an ordinary Windows, macOS or Linux computer in two steps. Nothing here uses a
privileged mechanism, needs the network or modifies Cue.

1. **Format a spare USB stick as exFAT and name the volume `CUE_BACKUP`** with the computer's own disk tool (Windows: File
   Explorer, right-click the drive, *Format*, file system *exFAT*, volume label `CUE_BACKUP`; macOS: Disk Utility, *Erase*, format
   *ExFAT*, name `CUE_BACKUP`, scheme *Master Boot Record*; Linux: your disk utility, or `mkfs.exfat -L CUE_BACKUP /dev/sdXN` as
   root, **after checking twice that `sdXN` is the spare stick**). This erases the stick; use an empty spare, never a playback stick.
2. **Mark it.** On **Linux or macOS** use the unprivileged tool shipped in the repository, `scripts/cue-mark-backup-media.py`
   (standard library only, Python 3.8 or newer, no Cue installation needed), naming the volume's root:
   `python3 scripts/cue-mark-backup-media.py /media/you/CUE_BACKUP` (macOS `/Volumes/CUE_BACKUP`). It opens the volume once and
   holds it, shows what it will do, asks for a typed `yes` that belongs to *that held volume*, proves again just before the write
   that the path still names the same volume and that it still looks blank, writes the single versioned marker file
   `.cue-backup-media` exclusively and durably **through the held volume** (never through the path), verifies it, and stops.
   `--dry-run` checks without writing. A stick swapped in at the same path after you confirmed is refused; one swapped in during
   the final instant cannot be written through the path at all. A failed write removes only the file it provably created.
   On **Windows** the tool does not write (the platform offers no equivalent of a held directory descriptor, and a path check
   is not proof of identity): run `py scripts\cue-mark-backup-media.py --print-marker`, which touches no volume and prints the
   marker, save that single line as a plain text file named exactly `.cue-backup-media` at the root of the `CUE_BACKUP` volume (in
   File Explorer enable file extensions so the name has no `.txt`), and check the drive holds nothing else you care about. Do the
   same by hand anywhere the tool refuses. Eject the stick safely from the computer.

What the tool refuses (exit 2, nothing written): a path that is not the root of a mounted volume, a symlink, the system, home,
working, interpreter or tool volume, **any volume with audio files at its root (a Cue playback stick is never converted)**, a volume
with other files (unless `--allow-other-files`, which never overrides the audio rule), a different file already named like the
marker, a volume that changed after the confirmation, and any computer that cannot bind the write to the volume. An already valid
marker is left untouched. It never formats, repartitions, relabels, deletes or overwrites anything. The manual procedure has no
such checks: only you can see that the stick is the spare one.

Appliance-side limits today, stated plainly: the appliance recognises such a stick by its hardware identity and the marker (the
label and exFAT are the recommendation, not the authority) and refuses a protected, import or unknown device. Mounting remains the
existing USB handling's job (`NOT_MOUNTED` otherwise). Cue Core has no unmount privilege, so after a backup the state reaches
`synchronised`: unmount or eject the stick with the system before unplugging; `safe_to_remove` appears only once the filesystem is
positively seen unmounted. A practical check on the appliance is qualification Q43-24 to Q43-26, **NOT RUN**.

## Operator runbook

1. Insert a spare USB stick. Nothing happens. Choose **Inspect media**; the stick is listed with its capacity and role.
2. Prepare the stick outside the appliance (previous section). *Appliance-side* **Prepare for backup** / **Erase and prepare** is disabled in this release (`PRIVILEGE_UNAVAILABLE`); it is described here for the future qualified feature only.
3. Wait for **Ready for backup**. If it says refused, failed or interrupted, nothing was resumed; start again deliberately or use another stick. A stick whose state is `device removed` must be reinserted and prepared again.
4. Choose a backup profile and save material (ADR 0031, 0037); the stick is claimed while the transaction runs.
5. After a verified backup optionally **Review material for removal**; this is separate and nothing is preselected.
6. Use **Safely remove USB media**. Unplug only when it says `safe_to_remove`; `synchronised` means the writes are flushed but the volume is still mounted, so unmount it with the system first.
7. To restore, insert the stick (prepared media, or compatible media that already holds valid archives) and choose **Restore setlist** or **Restore selected songs**.

## Physical qualification checklist (operator-run, designated expendable media only)

All rows **NOT RUN**. Never use media holding anything of value; the procedure erases it.

| # | Check | Status |
|---|---|---|
| Q1 | Install the socket and service units; prepare a designated stick; `fsck.exfat`, mount on Windows, macOS and Linux | NOT RUN |
| Q2 | Sticks with and without a unique serial; two identical sticks inserted together (both must be refused as ambiguous) | NOT RUN |
| Q3 | Boot disk, internal SSD and the durable-store disk are refused by the real helper (read-only probe first; never attempt the destructive step) | NOT RUN |
| Q4 | Remove the stick during preparation; reinsert; the state is honest and a new deliberate preparation succeeds | NOT RUN |
| Q5 | Replace the stick at the same port between confirmation and execution; confirmation is void | NOT RUN |
| Q6 | Existing FAT32, exFAT, NTFS and ext4 media holding valid archives are recognised and usable without reformatting | NOT RUN |
| Q7 | Backup export with USB removal and with media replacement; clean-instance restore | NOT RUN |
| Q8 | Actual SSD and removable-media capacity, `free_bytes()` against `df`, FAT32 1 GiB chunking | NOT RUN |
| Q9 | Safe-removal behaviour and real durability after `sync` | NOT RUN |
| Q10 | Helper unreachable, not root, missing `mkfs.exfat`, missing or loose-permission configuration: refusals before mutation | NOT RUN |
| Q11 | `/dev/disk/by-diskseq/<seq>` and `<seq>-part1` exist on the appliance's kernel/udev, the `BLKGETDISKSEQ` handle check and `diskseq` in sysfs behave as designed; pull and replace a stick between each phase (designated expendable sticks) and observe no write on the replacement | NOT RUN |
| Q12 | `/proc/self/mountinfo` resolution of `/`, `/boot/efi`, swap and the store on the real OptiPlex layout (read-only probe) | NOT RUN |
| Q14 | Which of `mkfs.exfat`, `mount`, `fsck.exfat` re-open their node by path, and whether a replacement can win that window (designated expendable sticks) | NOT RUN |
| Q15 | The retained descriptor reserves the kernel minor on this kernel (replacement cannot reuse it while held) | NOT RUN |
| Q16 | The in-process MBR is accepted by the target OSes and `fsck.exfat` | NOT RUN |
| Q17 | The private mountpoint cannot be substituted between mount and marker write | NOT RUN |
| Q18 | Opening the gate (`QUALIFICATION`) is justified only when Q11 and Q14 to Q17 pass | NOT RUN |

## Traceability

Existing acceptance rows are the nearest owners (A39, A42, A46, §11.4). The specification owner should add rows for: media inspection and classification; two-stage preparation and invalidation; protected-device refusal and helper independence; failure honesty and interruption; the privilege boundary (argv allow-list, no shell); generic archive naming under clock uncertainty; physical preparation (hardware, NOT RUN). Until ADR 0042 is Accepted its scenarios stay `@status:proposed`.
