# ADR 0037: Export to a versioned, chunked directory archive with a manifest, per-chunk digests and a completion marker

Status: Accepted (owner, 2026-12-26, V4.1 review decision). The architecture below is accepted: versioned directory archives, a JSON manifest, content-addressed audio assets, SHA-256 verification, the recommended 1 GiB chunk size, streaming export without a large local temporary copy, read-back verification, an explicit completion marker, transactional completion and safe, non-overwriting restoration. **Acceptance does not authorise V4.3 implementation in the V4.1 PR**, and physical qualification on real removable media (A42, A46) remains NOT RUN. Nothing of this ADR is implemented in the runtime; only isolated prototypes exist (`tests/prototypes/i17_archive.py`).

Proposal reference: P14 (spec §11.4.3). Specification: [creative-performance-appliance](../specs/creative-performance-appliance.md). Register: [V2-DECISIONS](../V2-DECISIONS.md). Evidence: [INVESTIGATIONS-I17](../INVESTIGATIONS-I17.md).

Depends on: ADR 0031

## Decision scope

Technology: the portable representation written to a backup device and read by restore: container, serialization, checksum, chunking and what the manifest must carry. The contract (profiles, receipts, transactions, evidence, restore rules) is ADR 0031 and is not reopened here. The format is **not final** until the owner accepts this ADR; no incompatible format is to be implemented before then.

## Context

The backup target is an ordinary USB stick or disk the operator can use elsewhere: FAT32, exFAT, NTFS or ext4, read on Windows, macOS and Linux. FAT32 cannot hold a file of 4 GiB or more; assets are multi-gigabyte; there is no room for a large local temporary copy; an export can be interrupted by removal, a full target or power loss; and an archive from an untrusted or damaged source must never be able to write outside the library.

## Proposal

A **directory** (the operator sees ordinary files), named `<name>` once complete:

- `manifest.json`: integer `format`, the profile (`performance` or `full`), the structure (songs, revisions, cue order, Bus A and Bus B routing, offsets, loops, release and stop behaviour, pinned normalisation gain with provenance, rendered stems; for `full` also recipes, retained sources, instrument identity and version, creative-session relationships) and, per asset digest, its size and ordered chunk list (index, size, SHA-256).
- `assets/<aa>/<digest>.<NNNNN>`: content-addressed chunks of at most **1 GiB** (chosen below the FAT32 limit of 4 GiB minus one byte and small enough to verify and retry cheaply), lowercase hexadecimal names and a five-digit index, so no name depends on case, reserved Windows names, trailing dots or characters outside `[0-9a-f.]`, and no directory exceeds 256 sub-directories of modest size.
- `COMPLETE`: the completion marker, written last, holding the SHA-256 of `manifest.json`.
- **Transaction:** write to `<name>.partial`, streaming each local asset once in bounded blocks straight into chunk files (no local temporary copy), fsync, **read back every chunk and every whole asset from the target** before the marker is written, fsync, then rename `<name>.partial` to `<name>` and synchronise the parent. A final name therefore exists only for an archive that was verified; interruption, removal, ENOSPC and cancellation leave only the visibly incomplete `.partial` and change no local content, build or earlier receipt. Only after the rename is a receipt recorded (ADR 0031).
- **Integrity:** SHA-256 (already the content identity of the domain model) per chunk and per asset, plus the manifest digest in the marker. A local source that no longer matches its identity refuses the export.
- **Untrusted input:** no path is ever read from an archive; every file name is generated from a validated digest and a computed index. A manifest is size-bounded and strictly validated (types, digest syntax, contiguous chunk indexes, sizes); symbolic links, devices, FIFOs, unexpected entries and a missing dependency are refused before anything is staged into the library; a newer `format` is refused with a stable code, never read best-effort; an older one is restored.
- **Restore** verifies the whole archive first, stages and then publishes by rename, deduplicates by content digest, never overwrites a newer local revision (a conflict is restored as a copy, ADR 0031) and never activates or plays anything.

## Acceptance gates

- **Contract gate (no hardware):** none (technology ADR; the contract is ADR 0031).
- **Technology gate:** owner acceptance of this recommendation; the V4.3 implementation repeats the round-trip, interruption and adversarial-corpus tests against the real code.
- **Qualification (separate, never a contract gate):** real FAT32, exFAT, NTFS and ext4 media, USB removal during export, and a clean-instance restore (A42, A46), all NOT RUN; the simulated FAT32 limits used so far are not removable-media evidence.

## Alternatives

- **One tar or zip file.** Rejected: FAT32 cannot hold it (a multi-gigabyte archive needs splitting anyway), one flipped bit or a truncated tail forces a whole-file pass, a single song cannot be verified or restored without reading around the rest, and a streaming writer that is interrupted leaves a file that looks like a backup. (Zip64 and tar could carry large files on exFAT or NTFS, but not on FAT32.)
- **Split archive volumes** (`.001`, `.002`). Rejected: loses per-asset verification and deduplication, and a missing volume invalidates everything after it.
- **A SQLite file or another binary container holding the audio.** Rejected: FAT32 file limit, a binary format to maintain, no plain-file inspection by the operator.
- **A disk image.** Rejected: needs a privileged mount and is not portable.
- **A plain recursive copy.** Rejected (ADR 0031): no verification, receipts or dependency closure.
- **Larger or configurable chunk sizes.** Not selected: 1 GiB is the recommendation; the manifest records the actual chunk sizes, so the value can change without a format change.

## Consequences

Plain files the operator can see, copy and keep; per-chunk and per-asset verification; resumability granularity of one chunk (resumption is not part of this proposal); a long-lived commitment to the manifest schema and to the rule that every release restores every earlier format version. The manifest grows with the number of chunks (about 100 bytes per chunk).

## Validation

Round trip of a synthetic structure (cue order, Bus A and Bus B routing, offsets, loops, release and stop behaviour, pinned gain, instrument identity), chunking under a simulated FAT32 file limit, a single oversized file refused, interruption at each export boundary, target full and target removed, no local temporary copy, a corrupt local source, and an adversarial corpus (truncated, flipped, missing and unexpected files, links and FIFOs, hostile and case-folded names, newer version, oversize and malformed manifest, missing marker, tampered manifest) in `tests/test_investigations_v4.py`; a measured 4.5 GiB export. Real media is separate evidence.

## Explicitly not decided

The file name of the archive, the final manifest schema, the checksum algorithm beyond SHA-256 for this proposal, encryption (none proposed), resumable export, compression (none proposed: audio is already compressed or incompressible), and where receipts are stored (ADR 0036).

### Implementation record (V4.3, software; the accepted container is unchanged)

The container is implemented in `cue/archive/` as accepted: a generated name, `manifest.json`, chunked `assets/<aa>/<digest>.<NNNNN>` and a last-written `COMPLETE` marker; `<name>.partial` while writing; verified by reading back from the medium; a non-overwriting rename and a directory sync. Format number 1. Archive names are generated and at most 64 characters. A newer format is refused with a stable code before the manifest is read further. Hostile input (links, devices, odd names, oversized or malformed documents, missing or surplus chunks) is refused before any write. See [BACKUP-AND-RESTORE](../BACKUP-AND-RESTORE.md).
