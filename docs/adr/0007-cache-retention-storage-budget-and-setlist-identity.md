# ADR 0007: Cache retention, storage budget and setlist identity

Status: Accepted (M2)

## Context

The target SSD is 128 GB. The cache is a replaceable playback cache, never an archive; the owner must never clean it manually.

## Decision

- **Retention**: ACTIVE plus at most one PREVIOUS (`cache.retain_previous` 0 or 1; anything else is rejected), at most one STAGING candidate. Everything unreferenced is obsolete and deleted automatically at startup, before an import needing room, and after every import outcome and activation (`cleanup`, idempotent, failures reported and retried at the next boundary).
- **Budget** (configurable ceilings, not allocations; defaults 20 GiB total, 8 GiB per setlist, 15 GiB free reserve): total usage counts all allocated bytes under the cache root (active, previous, staging, obsolete, metadata, temporary data). A candidate's cost is block-rounded file sizes plus 4 KiB per file and 1 MiB slack. Before importing, `usage + cost <= max_total` and `free - cost >= min_free` must hold. If not, reclaim in this order: abandoned staging, obsolete generations, the previous generation. The active generation, anything the app reports as referenced, and any in-progress transaction are never deleted. Still short: reject with numbers. While copying, free space is re-read every 16 MiB (and per file) and the reserve re-checked for the bytes still to write; ENOSPC/EDQUOT fail the import. Imports are serialised by a lock, so they cannot jointly exceed limits. Config requires `max_total >= 2 * max_setlist`.
- **Identity**: SHA-256 over the ordered list of (filename, size, SHA-256 of content). Filenames and sequence are included; volume labels, device identifiers and timestamps are not. The generation id is this fingerprint, so identical content from any device is the same generation, and a candidate equal to PREVIOUS is promoted without copying (after a checksum check of the cached files).

## Alternatives

Fixed preallocation (wastes a small SSD, rejected); LRU history of many setlists (unbounded growth in practice; out of scope); timestamp-based identity (unreliable on FAT).

## Consequences

The reserve cannot be guaranteed against other writers; Cue detects and aborts, not prevents. Unusual allocation behaviour (compressing/deduplicating filesystems) can make estimates off; the in-copy check is the backstop. Filenames differing only in Unicode normalisation are distinct (ADR 0002).

## Validation

`tests/test_importer.py` (IdentityTests, BudgetTests, BoundedGrowthTests: 150 distinct imports stay at <= 2 generations).
