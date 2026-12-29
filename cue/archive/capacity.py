"""Destination capacity of one archive, ALLOCATION-AWARE (ADR 0043 section 11.5, decision D3; PR 39 F04). One pure estimator used by backup planning,
grouped planning, the confirmation (the plan identity binds the assumption) and the writer's preflight, so no two of them can disagree.

A removable filesystem allocates every file in whole allocation units (a FAT32 or exFAT cluster can be 128 KiB or more), so the bytes a medium
needs are NOT the payload bytes plus a constant: each chunk file, each timing document, the manifest and the completion marker is rounded up
individually, and every directory (the archive, `assets`, and one fan-out directory per two-hex prefix) occupies at least one unit. Files are
never assumed to share an allocation: only identical CONTENT (one digest) is shared, and it is written once.

Where the filesystem REPORTS its allocation unit (`statvfs` fragment size of the confirmed volume) that is used. Where it is unavailable a
DOCUMENTED CONSERVATIVE ASSUMPTION is used (`ASSUMED_UNIT`, the T0 prototype's 128 KiB): an assumption no medium has confirmed, never a silent fall
back to 4096 bytes. Real FAT32 and exFAT allocation is outstanding hardware qualification (A42, A46: NOT RUN). Pure; no I/O."""
from dataclasses import dataclass

ASSUMED_UNIT = 128 << 10          # the T0 conservative assumption when the filesystem reports nothing usable
MIN_UNIT, MAX_UNIT = 512, 1 << 30
DIRENT_BYTES = 256                # a long-named directory entry (the longest chunk file name) costs up to this many directory bytes
SLACK_UNITS = 3                   # the medium's own directory entry for the archive, the rename and filesystem bookkeeping
MARKER_BYTES = 512                # a completion marker is a few dozen bytes; the bound is generous


@dataclass(frozen=True)
class Allocation:
    unit: int
    basis: str                    # 'reported' (the filesystem said so) | 'assumed' (nothing usable was reported: the documented estimate)

    def as_dict(self) -> dict:
        return {'unit_bytes': self.unit, 'basis': self.basis}


def resolve(reported) -> Allocation:
    """The allocation to plan with. A reported unit must be a positive integer within sane bounds (a nonsensical report is not evidence)."""
    if type(reported) is int and MIN_UNIT <= reported <= MAX_UNIT:
        return Allocation(reported, 'reported')
    return Allocation(ASSUMED_UNIT, 'assumed')


def alloc(n: int, unit: int) -> int:
    """The bytes a file of `n` logical bytes occupies: whole units; an empty file occupies none (its directory entry is counted separately)."""
    return 0 if n <= 0 else -(-n // unit) * unit


def _dir(entries: int, unit: int) -> int:
    return unit * max(1, -(-entries * DIRENT_BYTES // unit))


def estimate(sizes, chunk_size: int, manifest_bytes: int, allocation: Allocation, prefixes=None) -> dict:
    """`sizes` = {digest: size} of the unique closure (identical content once). `manifest_bytes` is the serialised length of the manifest that will
    be written (chunk lists included). Every chunk file is rounded up on its own."""
    unit = allocation.unit
    files = allocated = logical = 0
    by_prefix: dict = {}
    for digest, size in sizes.items():
        full, rem = divmod(size, chunk_size)
        n = full + (1 if rem else 0)
        logical += size
        files += n
        allocated += full * alloc(chunk_size, unit) + alloc(rem, unit)
        by_prefix[digest[:2]] = by_prefix.get(digest[:2], 0) + n
    allocated += alloc(manifest_bytes, unit) + alloc(MARKER_BYTES, unit)
    directories = _dir(3, unit) + _dir(len(by_prefix), unit) + sum(_dir(c, unit) for c in by_prefix.values())
    required = allocated + directories + SLACK_UNITS * unit
    return {'payload_bytes': logical, 'chunks': files, 'files': files + 2, 'allocated_bytes': allocated, 'directory_bytes': directories,
            'required_bytes': required, 'allocation': allocation.as_dict(), 'manifest_bytes': manifest_bytes}
