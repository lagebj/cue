# ADR 0031: Provide transactional setlist export, revision-aware backup evidence, explicit archival and silent restoration

Status: Accepted (owner, 2026-12-26, milestone V4 prompt). Contract only; nothing of export, restore or archival is implemented (V4.3), and the archive container is ADR 0037 (Accepted 2026-12-26 as an architecture; unimplemented). V4.1 implements only the backup-evidence and reclamation-review **contracts** over simulated inventory.

Proposal reference: P14 (spec §11.4). Specification: [creative-performance-appliance](../specs/creative-performance-appliance.md). Register: [V2-DECISIONS](../V2-DECISIONS.md).

Depends on: ADR 0016, ADR 0017, ADR 0020

## Acceptance history

- **2026-12-26, owner (V4 milestone prompt):** accepted as a contract, subject to the refinement below. Acceptance is **not** acceptance of a serialization or archive format, a database, a new runtime dependency, a migration mechanism, physical removable-media qualification or production deployment. I17's software part is complete and its recommendation is a separate Proposed ADR.

## Refinement of 2026-12-26 (owner, V4): post-backup storage reclamation

- **Backup never deletes local content**, and backup and archival stay distinct. After a successfully completed and **read-back-verified** backup the operator may be offered an optional shortcut, "Review material for removal", into the separate archival workflow. It is navigation, not part of the backup transaction; the operator can dismiss it and retain everything; there is no default deletion action, no automatically selected material, no automatic reclamation and no combined backup-and-delete checkbox.
- **Backup completion information:** the exported setlist or song selection, the exported revision, the profile, the USB target identity, the verification result, the exported size, the eligible locally reclaimable size where available, and the safe-media-removal status.
- **The review** states which songs or material the completed backup covers, which remain protected, which local bytes can really be reclaimed, which creative capabilities would be lost, and whether the backup preserves playback only or also editable creative material. **A Performance backup is never presented as a full backup** of source recordings, retained takes or editable arrangements; Full project backup remains the recommended default for long-term archival. Material the selected profile does not cover is classified not backed up and takes the established doubled confirmation; that doubled confirmation stays in force.
- **A receipt is history.** It proves that a backup was verified then, not that the medium still exists or is readable. The immediate review keeps the exact verified revision and closure as context. Before **any** removal the appliance revalidates the revision, backup coverage, protection, reference counts and reclaimable bytes and obtains a separate explicit confirmation; if anything changed it refuses the stale decision and offers a fresh review. Active and previous performance material, pinned material, referenced assets and outstanding transactions stay protected and **no confirmation overrides a protection**. A failed, incomplete, cancelled or unverified backup never creates eligibility.
- The logical contract is `cue/storage/review.py` (`backup_summary`, `review_from_receipt`, `revalidate`) and the controller operations `inspect.backup_review`, `inspect.storage_review`, `storage.archive` and `storage.remove` (spec §11.5.4); only the read-only inspections work today, and the destructive operations report `unavailable` until V4.3.

## Decision scope

Contract: what an export preserves, the two export profiles, the export and restore transaction semantics, backup evidence and freshness, the retention classes involved in archival, mode admission and the isolation of backup media from the import workflow. The archive container, serialization, checksum algorithm, chunking and where receipts are stored are **not decided here** (proposed separately in [ADR 0037](0037-portable-directory-archive.md), Proposed). This ADR extends ADR 0017 and ADR 0020; it does not amend or supersede either, and it changes no accepted ADR (ADR 0002, 0004 and 0008 keep the root-only, read-only stick workflow exactly).

## Context

The appliance has about 128 GB of SSD and, in V2, accumulates imported samples, retained sources, approved renders and published arrangements. ADR 0017 makes the appliance authoritative and says created audio is never written to the setlist stick; the specification (§11.4) previously described backup only generically. Without a defined export the appliance would be the sole holder of the band's material, and without a defined archival the operator could only free space by deleting. Conflict C15 in [reconciliation](../specs/reconciliation.md).

## Proposal

- **Export is a portable representation of an authored performance**, of a published immutable revision, never a recording of live output. Indefinite layers are exported as finite approved assets plus deterministic playback instructions. Two profiles share one workflow: **Full project backup** (recommended default; adds recipes, retained sources, editable arrangement information, provenance) and **Performance backup** (approved audio, structure, routing, effective parameters, loop/timing/stop behaviour).
- **Export is a bounded storage transaction**: resolve the complete asset closure; confirm a selected writable backup device and calculate space; protect referenced assets for the transaction; no large local temporary copy; stage into a visibly incomplete representation; read back and verify; only then record an export receipt. Interruption, removal, ENOSPC and cancellation leave local content, published builds and prior receipts untouched. An incomplete export is never presented as a backup.
- **Evidence is revision-bound.** A receipt binds one immutable revision and asset closure, profile, time and verification result. A later edit or republish does not inherit it. Freshness states: never exported, exported and verified, modified since last verified export, interrupted or failed, archived (locally removed), restored. A receipt is historical evidence, not proof of the medium's present state. No alerting framework.
- **Retention.** Retention classes (active, protected by published revisions, approved or pinned, exported with verified evidence, archived-eligible, disposable) refine ADR 0020. Export never weakens protection and never triggers automatic deletion. **Archival is an explicit operator action**, allowed only for material not referenced by a protected revision or pending transaction, and **without any requirement for a verified export**: when a song with created or approved content has no verified export of its current revision, removal needs a doubled, distinct confirmation (consequences, then an explicit "you have not created a backup" warning, validated against a fresh revision), and it never overrides protection (owner decision 2026-12-20). Raw input captures (for example a guitar DI also held in the band's DAW) need not be retained. Shared bytes are reclaimed only when unreferenced; the displayed reclaimable figure is the bytes actually freed. Consistent with ADR 0017, a song still referenced by a setlist is first removed from it as a separate step.
- **Restore is silent, transactional and non-overwriting**: validate archive and schema version, verify integrity and dependencies, refuse traversal and unsupported versions, enforce budgets and the reserve, deduplicate by digest, resolve identity and revision conflicts explicitly, never overwrite a newer local revision, never substitute or regenerate audio, never change the active selection or start audio. Activation is a separate explicit idle action (ADR 0020).
- **Admission.** Export, restore, archival and destructive storage operations are MANAGEMENT-only and idle-only (ADR 0016); they block the transition to PERFORMANCE while in progress.
- **Media.** Import sticks stay read-only, manifest-free and display-free; Cue never writes to them. Backup devices are explicitly selected writable media, confirmed before the first write, and never trigger import or activation. An archive is never imported as a stick, and a stick is never offered as a target.
- The display issues semantic commands; the appliance owns storage and state (ADR 0023). The V1 status display (ADR 0030) is not a management surface.

## Refinement of 2026-12-25 (layers, stems and instruments)

- **Full project backup** preserves, to the extent the selected archive profile supports it, the editable layer structure, recipes, musical profiles, retained stems and the creative dependencies needed to continue editing, and records which instrument (catalogue identity and version) each layer used. It does **not** contain factory instruments (ADR 0033), which are provisioned separately; a restore reports every layer whose instrument is not installed as unable to regenerate, while its retained stems stay usable.
- **Performance backup** preserves what reproduces approved playback and requires neither the creative engine, an instrument library nor an AI model. Restoring a playable published performance never requires regeneration of approved audio.
- Unchanged stems shared between revisions are stored once.
- **Creative sessions (2026-12-25).** A full project backup preserves retained editable session material (cue slots and their intent, captures, takes, passage labels and associations, candidate references, session state) where the archive profile supports it; restoring a session never resumes recording or generation and never plays audio. A performance backup never depends on session data.

## Acceptance gates

- **Contract gate (no hardware):** owner decision on the profiles, evidence model and archival policy (**accepted 2026-12-26**); I17 (software) on the archive container and large-file handling (**software part complete 2026-12-26**, [INVESTIGATIONS-I17](../INVESTIGATIONS-I17.md); recommendation in ADR 0037, Proposed).
- **Technology gate:** archive container, serialization and checksum after I17, and receipt storage with the I15 mechanism: archive container: **ADR 0037 Accepted 2026-12-26**; receipt storage with the I15 mechanism stays **open** until ADR 0036 is accepted.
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

Archive container and extension, serialization, checksum algorithm and chunking (working direction only: a directory with a JSON manifest, content-addressed per-asset files and a completion marker, to be confirmed or rejected by I17), and any numeric values.

## Decisions recorded with this proposal (owner, 2026-12-20, pending acceptance of the ADR)

- Receipts: appliance-side small files via the ADR 0006 stage-and-rename pattern; latest verified receipt per revision and profile plus the five most recent failed attempts; a copy in the archive manifest.
- Versioning: integer format version; every release restores every earlier version; a newer version is refused with an "update Cue" message, never read best-effort.
- Restore conflicts: first release offers only restore as a copy or skip; never overwrite.
- Archival without a verified export is allowed with the doubled confirmation above.
- **The appliance owns the doubled confirmation (owner decision 2026-12-26, review finding F01).** A flag asserted by the controller is not evidence that an earlier confirmation happened. The core issues the first challenge (the consequences), records its completion for that exact session, control epoch, operation, selection and domain revision, issues a second, distinct challenge, and only after that revalidates everything and runs the executor. The second stage cannot be obtained directly; tokens are single use; a disconnect, an epoch or revision change, another selection, changed backup evidence or protection voids the first stage; the state is bounded; no confirmation overrides a protection. Material covered by a verified backup of its current revision, and imported-only material, needs one confirmation.
- **Reclaimable and backed-up figures (finding F03).** Bytes that cannot currently be removed are never reported as reclaimable; the completion review separates removable bytes the backup covers, removable bytes it does not cover (for a Performance backup, the editable material) and protected bytes, says that removing a whole song also removes its uncovered editable material, and never presents a Performance backup as a full one.
- **Status of the container: Accepted (ADR 0037, owner 2026-12-26).** Real export, restore and archival remain V4.3 work.
- Raw input captures need not be retained; approved renders and published assets are always protected and exported.

### Implementation record (V4.3, software; no decision changed)

Implemented as software in V4.3 ([BACKUP-AND-RESTORE](../BACKUP-AND-RESTORE.md)): Performance and Full-project export, revision-aware persistent receipts, per-song freshness, whole-setlist and per-song restore (copy or skip; never overwrite; never activate), explicit archival and the appliance-owned doubled confirmation over the existing retention graph, and the controller operations. Clarifications that restate the contract: a verified receipt covers only the exact song revisions and dependency closure it names; an attempt that is failed, cancelled, interrupted or unconfirmed creates no removal eligibility; restore leaves selection, arming and audio untouched. Physical behaviour (A42, A46) is NOT RUN.
