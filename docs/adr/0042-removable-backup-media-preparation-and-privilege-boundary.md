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
3. **One fixed operation**, `prepare_backup_media`, with exactly five fields: operation, a stable hardware identity (`usb:<vid>:<pid>:<serial>`), the expected capacity, a generated media UUID and an optional date. **No path, command, filesystem, label, partition scheme or option can be supplied.** The device node, GPT layout (one Microsoft basic-data partition spanning the device), exFAT and the label `CUE_BACKUP` are constants of the helper.
4. **The helper decides for itself.** It re-reads `/sys`, `/proc/mounts` and `/proc/swaps`, finds the identity exactly once with the stated capacity, and re-applies the same pure protection rules (boot, internal or non-USB, store, system mounts, swap, LVM, RAID, dependent devices, ambiguous identity). Anything it cannot establish is a refusal. Core's own check is a convenience and an early refusal, never the authority.
5. **Argument vectors only.** A fixed set of argv shapes (`umount`, `wipefs`, `sfdisk`, `udevadm settle`, `mkfs.exfat`, `mount`, `fsck.exfat -n`, `sync`) passes an allow-list guard before the runner; `shell=False`; a minimal environment; bounded output and timeouts.
6. **Fail before mutation.** Not root, a missing utility, an unknown or protected device, an unreachable helper: refused with a stable code and the statement that nothing was changed. After the first destructive step, any failure says that former content is **not** preserved; a lost helper connection is reported as interrupted, never as success.
7. **Confirmation is the appliance's.** Two distinct, single-use, bounded stages (select preparation with the erase warning; then "Erase and prepare" for the identified device) bound to hardware identity, topology revision, session, control epoch and operation, revalidated immediately before execution and voided by removal, replacement (also at the same kernel path), layout or mount change, import or transaction claims, or a session or epoch change. MANAGEMENT-only and idle-only. Never automatic at insertion, recognition or after a failure; never resumed after a restart.
8. **Marker.** `.cue-backup-media` at the volume root: JSON, `format` 1, `kind` `cue-backup-media`, a generated UUID, a nullable informational date. It recognises prepared media for the operator and **grants no authority**: it is distinct from device identity, writability, integrity and admission, and a missing, malformed or unreadable marker never invalidates compatible media with valid archives. A newer marker format is reported and preserved, never interpreted.
9. **Honest scope.** Formatting is media preparation, not secure erasure, and every response says so.

## Threat model and trust boundary

| Threat | Mitigation |
|---|---|
| A controller (or a compromised ZenPad) names a path or a command | The protocol carries only appliance-assigned media identities; the helper accepts no path or command field and rejects unknown keys |
| A compromised Cue Core asks for the boot disk or the store | The helper re-derives eligibility from the kernel's own view and refuses |
| Same-path swap (TOCTOU) between confirmation and formatting | Authority binds to hardware identity and capacity, not `/dev/sdX`; the helper re-finds the identity; a duplicate or missing serial is ambiguous and refused |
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

## Validation

`tests/test_media_*.py`: classification and every protection, the two-stage binding and its invalidations, replacement at a reused path, interrupted preparation and restart, refusal before mutation, failure after mutation, argv allow-list and no-shell assertions, request fuzz, the read-only discovery code, naming. Physical rows in [MEDIA-PREPARATION](../MEDIA-PREPARATION.md) are NOT RUN.

## Explicitly not decided

Installation and packaging of the socket and service units on the appliance; the mount mechanism that exposes prepared media to Cue Core (the existing USB handling is reused); secure erasure; MBR layouts; encryption; repair of damaged media; any controller operation names (the parent protocol registry owns them).
