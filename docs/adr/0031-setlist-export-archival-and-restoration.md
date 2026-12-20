# ADR 0031: Provide transactional setlist export, revision-aware backup evidence, explicit archival and silent restoration

Status: Proposed (V2; owner approval required). Nothing implemented; subject to the V2 implementation hold (docs/ROADMAP.md).

Proposal reference: P14 (spec §11.4). Specification: [creative-performance-appliance](../specs/creative-performance-appliance.md). Register: [V2-DECISIONS](../V2-DECISIONS.md).

Depends on: ADR 0016, ADR 0017, ADR 0020

## Decision scope

Contract: what an export preserves, the two export profiles, the export and restore transaction semantics, backup evidence and freshness, the retention classes involved in archival, mode admission and the isolation of backup media from the import workflow. The archive container, serialization, checksum algorithm, chunking and where receipts are stored are **not decided here**. This ADR extends ADR 0017 and ADR 0020; it does not amend or supersede either, and it changes no accepted ADR (ADR 0002, 0004 and 0008 keep the root-only, read-only stick workflow exactly).

## Context

The appliance has about 128 GB of SSD and, in V2, accumulates imported samples, retained sources, approved renders and published arrangements. ADR 0017 makes the appliance authoritative and says created audio is never written to the setlist stick; the specification (§11.4) previously described backup only generically. Without a defined export the appliance would be the sole holder of the band's material, and without a defined archival the operator could only free space by deleting. Conflict C15 in [reconciliation](../specs/reconciliation.md).

## Proposal

- **Export is a portable representation of an authored performance**, of a published immutable revision, never a recording of live output. Indefinite layers are exported as finite approved assets plus deterministic playback instructions. Two profiles share one workflow: **Full project backup** (recommended default; adds recipes, retained sources, editable arrangement information, provenance) and **Performance backup** (approved audio, structure, routing, effective parameters, loop/timing/stop behaviour).
- **Export is a bounded storage transaction**: resolve the complete asset closure; confirm a selected writable backup device and calculate space; protect referenced assets for the transaction; no large local temporary copy; stage into a visibly incomplete representation; read back and verify; only then record an export receipt. Interruption, removal, ENOSPC and cancellation leave local content, published builds and prior receipts untouched. An incomplete export is never presented as a backup.
- **Evidence is revision-bound.** A receipt binds one immutable revision and asset closure, profile, time and verification result. A later edit or republish does not inherit it. Freshness states: never exported, exported and verified, modified since last verified export, interrupted or failed, archived (locally removed), restored. A receipt is historical evidence, not proof of the medium's present state. No alerting framework.
- **Retention.** Retention classes (active, protected by published revisions, approved or pinned, exported with verified evidence, archived-eligible, disposable) refine ADR 0020. Export never weakens protection and never triggers automatic deletion. **Archival is an explicit operator action**, allowed only for material not referenced by a protected revision or pending transaction, with a verified export where the policy requires one (proposed: required for songs with created or approved content). Shared bytes are reclaimed only when unreferenced; the displayed reclaimable figure is the bytes actually freed. Consistent with ADR 0017, a song still referenced by a setlist is first removed from it as a separate step.
- **Restore is silent, transactional and non-overwriting**: validate archive and schema version, verify integrity and dependencies, refuse traversal and unsupported versions, enforce budgets and the reserve, deduplicate by digest, resolve identity and revision conflicts explicitly, never overwrite a newer local revision, never substitute or regenerate audio, never change the active selection or start audio. Activation is a separate explicit idle action (ADR 0020).
- **Admission.** Export, restore, archival and destructive storage operations are MANAGEMENT-only and idle-only (ADR 0016); they block the transition to PERFORMANCE while in progress.
- **Media.** Import sticks stay read-only, manifest-free and display-free; Cue never writes to them. Backup devices are explicitly selected writable media, confirmed before the first write, and never trigger import or activation. An archive is never imported as a stick, and a stick is never offered as a target.
- The display issues semantic commands; the appliance owns storage and state (ADR 0023). The V1 status display (ADR 0030) is not a management surface.

## Acceptance gates

- **Contract gate (no hardware):** owner decision on the profiles, evidence model and archival policy; I17 (software) on the archive container and large-file handling.
- **Technology gate:** archive container, serialization and checksum after I17; receipt storage with the I15 mechanism.
- **Qualification (separate, never a contract gate):** real removable media (USB removal during export, FAT32, exFAT and ext4 targets) on the OptiPlex, and a restore into a clean appliance.

## Alternatives

- Plain recursive copy of the cache or library to USB (rejected: no verification, no receipts, no revision binding, no dependency closure, no safe restore).
- Writing created audio back to the import stick (rejected: ADR 0017 and the read-only stick contract).
- Deleting locally as part of export, or automatically after export (rejected: exported does not mean durable; the USB copy may be lost).
- Exporting a rendered recording of each cue (rejected: loses structure, loops, buses and editability).
- Separate backup and archival products with different workflows (rejected: one coherent operator workflow with distinct destructive actions).

## Consequences

Asset identity, the asset closure and immutable revisions (ADR 0017, 0020) become load-bearing for backup correctness. The capability belongs to the asset-lifecycle milestone (V4), before durable creative material accumulates. Archive version compatibility becomes a long-lived commitment, so the format choice waits for I17.

## Validation

Scenarios in `features/v2/backup-and-archival.feature` (A39–A55) on fixtures and simulated media; fault injection at every export and restore boundary; adversarial archive corpus; clean-instance round trip; physical removable-media rows only through ACCEPTANCE.

## Explicitly not decided

Archive container and extension, serialization, checksum algorithm, chunking and large-file handling, where receipts are stored and how many are kept, the supported archive-version window, the conflict options offered on restore, and any numeric values.
