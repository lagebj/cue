# ADR 0047: A song that holds timing knowledge is archived and recovered completely, protected by one verified Full backup

Status: Accepted (owner decision D-T6-2, 2026-12-29; implemented in the V4T-T6 PR 40 remediation, software evidence only, hardware NOT RUN)

Proposal reference: P30 (see [V2-DECISIONS](../V2-DECISIONS.md)). Specification: [creative-performance-appliance](../specs/creative-performance-appliance.md) section 8.12. Operational detail: [STORAGE](../STORAGE.md), [BACKUP-AND-RESTORE](../BACKUP-AND-RESTORE.md).

Depends on: ADR 0043, ADR 0046

## Context

Until V4T-T6 the store refused to archive any song that held timing knowledge (`HAS_TIMING_KNOWLEDGE`), because a receipt alone was not complete replacement protection. A song would then be retained on the appliance **merely because** it held timing knowledge, which makes the storage limits unmanageable.

## Decision

The appliance does not permanently retain a song merely because it contains timing knowledge. A song with timing knowledge becomes eligible for complete archival when every existing archival protection holds **and** complete verified Full recovery coverage exists. The operator can (1) back up a song and its complete musical knowledge, (2) verify the backup, (3) review the consequences of removing the local song, (4) confirm the archival explicitly and separately, and (5) recover the complete song from the verified archive. **A successful backup never triggers local removal.**

Complete replacement protection means: **one** verified Full receipt that, judged by the single coverage rule (`inventory.coverage`) against the retained state as it is **now**, covers everything the song holds (audio, generated cues, editable arrangements, rehearsal observations, candidate profiles, approved revisions, lineage, working associations and required capability provenance); the song's association is faithfully reconstructable; and nothing is inferred from an earlier state, a Performance-only backup, a digest-only match, a legacy receipt without timing coverage or a collection of partial receipts. No acknowledgement can replace it.

All existing protections are unchanged: setlist dependencies, published, active, previous and other retained builds, pending transactions, pinned and shared objects and store integrity. A song may be backed up successfully while remaining ineligible for local archival, and the review says which.

## Consequences

- The established archival representation, transaction, tombstone and recovery mechanism is reused; there is no parallel mechanism. The archived song's timing records leave the catalog with it and its documents are collected by the existing recovery; the tombstone records the covering receipt.
- The review (`inspect.storage_review`) refuses with `TIMING_KNOWLEDGE_NOT_COVERED_BY_FULL_BACKUP` or `TIMING_KNOWLEDGE_NOT_FAITHFULLY_RECOVERABLE`, never as an acknowledgement; the store independently refuses at commit with the same reasons.
- Recovery is by the existing restore of the verified Full archive (identities, lineage and associations as ADR 0046 and ADR 0043 define). Hardware qualification of USB media remains NOT RUN.

## Evidence

`tests/test_storage_timing_archival.py`: the nine-step lifecycle through the controller (back up, verify, review, confirm, reclaim, restore on a clean store, identities, lineage), and refusals for missing Full coverage, a changed song state, a stale review, a retained build dependency and an interrupted archival.


## Second remediation (PR 40, F13; no change of the decision)

An absent live song is not necessarily an unused identity. After a complete archival the archival tombstone names the archive that recovered it (its export identity, kept beyond the receipt's compaction). Restoring that archive recovers the exact archived state under the established identity; restoring any older archive of the same identity is offered only as an independent copy, so removed revisions are never resurrected into the archived lineage. Evidence is bounded: when tombstones are compacted a single summary tombstone remains and every identity is then restored as a copy (absence of a tombstone is no longer proof that an identity was never archived); a genuinely clean appliance holds no summary and restores under the archive's own identities. See ADR 0043 "PR 40 second remediation record".


### Final remediation (PR 40, F15)

The archived-identity protection holds only while the archival history is trustworthy. Unreadable or unconfirmed evidence (it could be a newer archival) makes every identity restore as an independent copy; compaction replaces individual tombstones by the summary only once the summary is durable. The same verdict is re-applied by the store at the restore commit. See ADR 0043 "PR 40 final remediation record".


### Integrity remediation (PR 40, F17)

Which identities were archived, and by which archive, is recorded in the catalog (the archival ledger) in the same atomic commit as the archival; the evidence directory is history and no longer the basis of identity protection. See ADR 0043 "PR 40 integrity remediation record".
