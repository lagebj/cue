# ADR 0004: USB discovery via lsblk, read-only mounting via udisks2

Status: Accepted (M2). Software-verified with simulated devices; real hardware verification pending (docs/ACCEPTANCE.md).

## Context

Cue must find a USB setlist automatically, read it without ever writing to it, and not require a root service. Candidates: custom pyudev/netlink listener, `udevadm monitor`, polling `lsblk`, udisks2 over D-Bus, `mount` via sudo.

## Decision

- **Discovery**: poll `lsblk --json` (the OS's udev-derived view of block devices) every `usb.poll_interval_seconds` (default 2 s). No new Python dependency, no privilege, and startup, insertion and removal are all the same diff of the current device set (`cue/usb.py: parse_lsblk`, `cue/ingest.py: scan_once`). Latency up to one poll interval is acceptable for a manually inserted stick.
- **Eligibility**: a filesystem of a configured type (`vfat`, `exfat` by default; `ntfs` only if configured and tested) on a disk whose transport is `usb`, with a UUID or partition UUID, on a disk none of whose filesystems is mounted at a system path (`/`, `/boot`, `/boot/efi`, `/usr`, `/var`, `/home`, ...) or carries the cache. HID controllers, audio interfaces and other peripherals have no block device and never appear.
- **Identity**: filesystem UUID (else partition UUID). Never `/dev/sdX`. Labels are informational.
- **Multiple sources**: if more than one eligible filesystem is present Cue imports nothing and reports `ambiguous`; the active setlist is never replaced by enumeration order. When one remains it is imported.
- **Mounting**: `udisksctl mount --options ro,nosuid,nodev,noexec` (argument list, no shell). After mounting, the actual mount flags are read with `statvfs`; a mount that is not read-only is refused. A filesystem already mounted by another party is used only if it is already read-only, and is never unmounted by Cue. Cue unmounts only a mount it created, immediately after the import (the cache makes the stick unnecessary).
- Cue never writes a probe file to verify writability; the mount flags are the evidence.
- Nothing from the stick is executed; files are only read by Cue and, as untrusted input, by ffprobe/ffmpeg after being copied into the cache.

## Alternatives

Custom udev monitor (new dependency/privilege, more code); udisks D-Bus API (needs a binding; `udisksctl` is the supported CLI); sudo-wrapped `mount` (broader privilege); letting the OS automount (not deterministic or read-only guaranteed on a headless box).

## Consequences

Needs `util-linux` (lsblk) and `udisks2` at runtime. The service account needs the polkit rule in `deployment/polkit/50-cue-udisks.rules.example` (mount action only). Corrupt or dirty filesystems may fail to mount read-only; that is reported as an import failure. NTFS depends on the kernel/udisks driver and is unverified. `udisksctl` option acceptance and polkit behaviour are unverified until run on the Dell.

## Validation

`tests/test_usb.py` (fixtures, fake runner, real `lsblk` parse), `features/cue.feature` "USB source discovery".
