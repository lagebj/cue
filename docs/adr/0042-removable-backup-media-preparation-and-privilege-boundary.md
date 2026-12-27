# ADR 0042: Prepare spare USB backup media through an isolated, single-purpose privileged helper

Status: Proposed (awaiting the owner). The owner approved the **product requirement** on 2026-12-27 (V4.3 prompt): a simple, explicit, destructive preparation of eligible spare USB media, exFAT by default, generic naming, a versioned Cue marker and transport-independent appliance operations. The owner did **not** approve an arbitrary privileged execution mechanism and asked that any genuinely new privilege architecture be presented explicitly. This ADR presents it. Nothing here is an Accepted decision, a hardware qualification or a deployment; the software is tested only with simulated media and a mocked runner.

Proposal reference: P25 (spec §11.4). Specification: [creative-performance-appliance](../specs/creative-performance-appliance.md). Register: [V2-DECISIONS](../V2-DECISIONS.md).

Depends on: ADR 0016, ADR 0020, ADR 0023, ADR 0031

## Decision scope

How Cue Core, which never runs as root, erases and prepares a spare USB storage device; how a device is positively identified and protected; how destructive authority is bound and confirmed; the privilege boundary, its invocation mechanism and its threat model; the marker that recognises prepared media. Not the archive format (ADR 0037), the storage policy (ADR 0020) or any ZenPad interface.

## Context

The operator should be able to insert a spare stick, prepare it, save musical material, verify it and optionally reclaim local space without another computer. Formatting needs privilege (raw block device access, `mount`, `mkfs`), and Cue Core, which also serves a controller protocol and reads untrusted USB archives, must not be root. A mistake here is not recoverable: erasing the boot disk or the durable store destroys the appliance or the band's material. A device path (`/dev/sdb`) is unstable and a USB transport, a removable flag or a volume label is not proof of eligibility.

## Decision (proposed)

1. **Two processes.** Cue Core (unprivileged) decides, confirms and verifies. A separate **root helper** (`cue.media.helper`, a few hundred lines) performs the destruction. Core has no code path that formats.
2. **Invocation: a local Unix socket activated by systemd** (`cue-media-helper.socket`, `ListenStream=/run/cue-media-helper.sock`, `SocketUser=cue`, `SocketMode=0600`, `Accept=yes`; the service runs `python3 -m cue.media.helper` as root with `StandardInput=socket`, a minimal environment, `PrivateNetwork=yes`, `ProtectHome=yes`, `NoNewPrivileges=yes`, `RestrictAddressFamilies=AF_UNIX`, `MemoryMax`, `TimeoutStartSec`). One bounded JSON request in, one bounded JSON response out. No daemon is resident when idle, no `sudo` or polkit dependency, no setuid binary and no network. The units are specified in [MEDIA-PREPARATION](../MEDIA-PREPARATION.md); this PR installs nothing.
3. **One fixed operation**, `prepare_backup_media`, with exactly seven fields: operation, a stable hardware identity (`usb:<vid>:<pid>:<serial>`), the expected capacity, a generated media UUID, an optional date, and the confirmed device *instance* (kernel disk sequence and device number). **No path, command, filesystem, label, partition scheme or option can be supplied.** The device nodes (instance-bound `/dev/disk/by-diskseq/…` names derived by the helper), GPT layout (one Microsoft basic-data partition spanning the device), exFAT and the label `CUE_BACKUP` are constants of the helper.
4. **The helper decides for itself (independent eligibility).** It re-reads `/sys`, `/proc/self/mountinfo` (mounts by major:minor, resolved through partition parents and device-mapper/md/LVM slaves) and `/proc/swaps`, finds exactly one device matching identity, capacity, disk sequence and device number, and re-applies the same pure protection rules: boot (any disk behind `/`, `/boot`, `/boot/efi`, `/efi`, `/usr`, `/var`, `/home`, `/etc`, `/srv`, `/opt`), internal or non-USB, the disks holding the **appliance store and cache** and the **active import mount** (paths from ROOT-OWNED helper configuration `/etc/cue/media-helper.json`, never from the request), swap (partition or file), LVM and RAID members, holders and dependencies, ambiguous or missing identity, a missing kernel instance number. **Unreadable is not safe**: an unreadable mount table, swap list, holder or slave list, configuration, size, removable flag or unmappable store path refuses the operation. Core's check is a convenience and an early refusal, never the authority.
4a. **Device-instance binding.** A `/dev` name is reusable and a serial or filesystem UUID can repeat; neither is identity for a destructive act. The operator's two confirmations bind the kernel **disk sequence** (`diskseq`, assigned per device instance and never reused while the system runs) and device number together with the hardware identity and topology revision; a replacement at the same node, port, serial and capacity has a different sequence and inherits nothing. The helper opens the whole disk once (`/dev/disk/by-diskseq/<seq>`), verifies the **open descriptor** (`fstat` device number, `BLKGETDISKSEQ`), retains it for the whole operation and runs an explicit **fence** before every phase (admission, unmount, exclusive-use probe, wipe, partition, settle, layout, mkfs, mount, marker, fsck, sync, final): same instance, same facts, still eligible and unprotected, handle alive. A failed fence ends the operation with `DEVICE_REPLACED` or `DEVICE_REMOVED`; no destructive step runs afterwards. The destruction of old content (head and tail zeroing and a partition-table re-read) is written **through the retained descriptor**, which fails on a pulled or replaced device. External tools that must open a path (`sfdisk`, `mkfs.exfat`, `mount`, `fsck.exfat`, `umount`) are given only instance-bound `/dev/disk/by-diskseq/<seq>[-part<N>]` names (an allow-listed shape); the partition node is opened and its disk sequence checked immediately before each use. A tool or step that cannot be bound is refused, not run against a bare `/dev/sdX`.
5. **Argument vectors only.** A fixed set of argv shapes (`umount`, `wipefs`, `udevadm settle`, `mkfs.exfat`, `mount`, `fsck.exfat -n`, `sync`) passes an allow-list guard before the runner; `shell=False`; a minimal environment; bounded output and timeouts.
6. **Fail before mutation, fail closed after.** Not root, a missing utility or configuration, an unknown, ambiguous, replaced or protected device, a device in use by something else, a filesystem that cannot be unmounted, an unreachable helper: refused with a stable code and the statement that nothing was changed. A failed unmount of the new filesystem, a failed synchronisation, a failed filesystem check or an unverifiable marker is a failure, never a success. After the first destructive step, any failure says that former content is **not** preserved; a lost helper connection is reported as interrupted, never as success.
7. **Confirmation is the appliance's.** Two distinct, single-use, bounded stages (select preparation with the erase warning; then "Erase and prepare" for the identified device) bound to hardware identity, kernel disk sequence, topology revision, session, control epoch and operation, revalidated immediately before execution and re-checked by the helper and voided by removal, replacement (also at the same kernel path), layout or mount change, import or transaction claims, or a session or epoch change. MANAGEMENT-only and idle-only. Never automatic at insertion, recognition or after a failure; never resumed after a restart.
8. **Marker.** `.cue-backup-media` at the volume root: JSON, `format` 1, `kind` `cue-backup-media`, a generated UUID, a nullable informational date. It recognises prepared media for the operator and **grants no authority**: it is distinct from device identity, writability, integrity and admission, and a missing, malformed or unreadable marker never invalidates compatible media with valid archives. A newer marker format is reported and preserved, never interpreted.
9. **Honest scope.** Formatting is media preparation, not secure erasure, and every response says so.

## Threat model and trust boundary

| Threat | Mitigation |
|---|---|
| A controller (or a compromised ZenPad) names a path or a command | The protocol carries only appliance-assigned media identities; the helper accepts no path or command field and rejects unknown keys |
| A compromised Cue Core asks for the boot disk or the store | The helper re-derives eligibility from the kernel's own view and refuses |
| Same-path or same-serial swap (TOCTOU) between confirmation and formatting, between any two phases, or while the helper waits for admission | Authority binds the kernel disk sequence and device number as well as identity and capacity; retained verified descriptor; fence before every phase; instance-bound tool nodes; wipe through the descriptor; a duplicate or missing serial is ambiguous and refused |
| Core is compromised and names the system, store or import disk | The helper's own protections: mountinfo with major:minor, slaves, swap, root-owned store and import paths; unreadable means refuse |
| Stale or tampered helper configuration | Must be `root:root` and not group/world writable, strictly parsed; otherwise every request is refused |
| A hostile stick presenting a Cue marker or a crafted label | The marker grants nothing; eligibility is hardware- and topology-derived |
| A hostile stick with crafted filesystem content during preparation | The helper reads nothing from the old content and wipes it; it mounts only the freshly created filesystem, `nosuid,nodev,noexec`, at a fixed private mountpoint |
| Shell injection | No shell; fixed argv; guard allow-list; regular-expression-checked device nodes derived from `/sys`, not from the request |
| Denial of service by repeated requests | `Accept=yes` with systemd limits, a helper lock (one preparation at a time), bounded request, response and output sizes, timeouts |
| Silent lingering authority | No resident root daemon, no token, no cache; a request is authorised by the socket permission and is self-contained |
| Audit | One bounded structured line per step (the identity appears only as a short hash) to the journal |

The trust boundary is the socket: everything on the Core side is untrusted by the helper beyond the identity it is asked to look up. The helper trusts the kernel's `/sys` and `/proc` and the system utilities named by fixed argv.

## Alternatives

- **`sudo` with a restricted sudoers entry.** Workable and familiar, but adds a dependency not installed on a minimal Debian, argument-validation by sudoers pattern is fragile, and the per-request audit is weaker. Not selected; kept as a fallback.
- **polkit / udisks2.** A large generic disk-management surface (and D-Bus) for one operation, with ambient authority far beyond preparation of a backup stick. Rejected.
- **Running Cue as root, or giving it `CAP_SYS_ADMIN`/disk-group membership.** Rejected: untrusted archives and a network-free but controller-facing process would hold the power to erase any disk.
- **A resident privileged daemon.** More attack surface and state than a socket-activated one-shot. Rejected.
- **No preparation: require the operator to format elsewhere.** Honest and safest, and still possible, but it contradicts the product requirement of not needing another computer. The V4.3 archive and storage functions do not depend on this ADR: they work on any compatible, already formatted medium.
- **Other filesystems or operator choice.** Rejected by the owner (exFAT default, no choices).

## Consequences

A small, auditable privileged component and one systemd socket unit to install and qualify on the appliance. The unprivileged core stays testable with fakes. Real hardware behaviour (device identity of cheap sticks without serials, exFAT tooling, safe removal) is unproven until the operator-run qualification; sticks without a unique serial are simply not preparable.

### Residual risks (stated, not hidden)

- **Verify-to-exec window.** `mkfs.exfat`, `mount` and `fsck.exfat` open their node by path some milliseconds after the fence. A swap inside that window is only caught by the disk-sequence naming of the node (`/dev/disk/by-diskseq/<seq>` is maintained by udev and could lag a removal) and the next fence: **detected, not prevented**. The wipe and the partition table (written in-process as a 512-byte MBR; `sfdisk` is removed) go through the retained descriptor. The retained descriptor keeping the kernel minor reserved is platform behaviour that has not been tested. The design narrows the window; it does not claim to remove it. Qualification Q11 and Q14 to Q17 must show it on real hardware.
- **Enforced capability gate (round 2).** Because that guarantee is not established, the destructive path is **disabled in code**: `cue.media.helper.QUALIFICATION` is `None`, the helper refuses with `MECHANISM_NOT_QUALIFIED` before probing, root-owned configuration alone cannot open it, and the Cue-side preparer is disabled by default (`PRIVILEGE_UNAVAILABLE`). Opening it is a reviewed code change after qualification, separate from accepting this ADR.
- **No exclusive claim during the tools.** `O_EXCL` on the disk would block the tools, so the helper uses it only as a brief "nobody else uses this disk" probe before the wipe.
- **Partition-type ESP detection** is by mount point only; an unmounted EFI partition on a USB disk is not recognised as such (USB disks are never boot disks of this appliance).
- **Removable flag** is not required: many sticks report non-removable. USB transport from sysfs is required.
- **Formatting is not secure erasure**; head and tail zeroing and a new table do not sanitise the medium.
- A kernel or udev without `diskseq` or `by-diskseq` links makes every preparation refuse (fail closed).

### Required hardware qualification (all NOT RUN)

MEDIA-PREPARATION Q1-Q18 (Q14 to Q18 added in round 2), in particular Q2 (identical and missing serials), Q3 (system and store refusal, read-only probe), Q5 (replacement between confirmation and execution), Q11 (by-diskseq nodes and per-phase pull and replace on expendable sticks), Q12 (real mountinfo layout). The helper must not be installed on the appliance before the owner reviews this ADR.

## Validation

`tests/test_media_*.py` (`test_media_binding.py` is the F01 adversarial set): classification and every protection, the two-stage binding and its invalidations, replacement at a reused path and after every destructive phase (no destructive step follows a failed fence), identical and missing serials, unreadable topology, LVM and partition-parent resolution, import media, failed unmount and sync, concurrent attempts, stale confirmations, interrupted preparation and restart, refusal before mutation, failure after mutation, argv allow-list and no-shell assertions, request fuzz, the read-only discovery code, naming. Physical rows in [MEDIA-PREPARATION](../MEDIA-PREPARATION.md) are NOT RUN.

## Explicitly not decided

Installation and packaging of the socket and service units on the appliance; the mount mechanism that exposes prepared media to Cue Core (the existing USB handling is reused); secure erasure; MBR layouts; encryption; repair of damaged media; any controller operation names (the parent protocol registry owns them).
