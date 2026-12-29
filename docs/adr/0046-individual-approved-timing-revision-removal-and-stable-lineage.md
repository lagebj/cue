# ADR 0046: Removal of an individual unpinned approved timing revision and the stable revision lineage

Status: Proposed (raised by V4T-T6, 2026-12-29; **owner decision D-T6-1 requested**; nothing in this ADR is implemented and no destructive capability depends on it being accepted)

Proposal reference: P29 (see [V2-DECISIONS](../V2-DECISIONS.md)). Specification: [creative-performance-appliance](../specs/creative-performance-appliance.md) section 8.12. Operational detail: [TIMING-DOCUMENTS](../TIMING-DOCUMENTS.md), [STORAGE](../STORAGE.md).

Depends on: ADR 0043

## Context

ADR 0043 section 7 promises that an operator can "retire and explicitly remove an unpinned revision" and that "reclamation review lists timing working data and **unpinned revisions** as explicit, revalidated, operator-confirmed candidates for removal, with their backup state". T6 delivers the review and confirmation model for **working** data (observations and candidate versions) and the retention view that classifies every approved revision. It does **not** deliver removal of an individual approved revision, because the accepted representation contracts do not allow a revision to disappear without breaking a stated invariant. Nothing was weakened to hide this: every approved revision stays protected and the view says so with the stable reason `REVISION_REMOVAL_AWAITS_LINEAGE_DECISION`.

## The contract conflict (verified in code, each point independent)

1. **Contiguous stable numbering.** The catalog decoder refuses a song whose revision `index` values are not exactly `1..N` in order (`cue/store/timing_records.py`, the strict `index == position + 1` rule), and a **Full** archive's timing block requires consecutive indexes (`cue/archive/timing_block.py`, `reconstruction`). A new approval takes `index = len(revisions) + 1`. Removing any revision but the newest breaks the rule; removing the newest and approving again **reuses a number** for a different logical revision, which breaks "stable revision numbering" (an older receipt, report or operator note that says "revision 3" would then name different knowledge).
2. **Supersession names a retained earlier record.** `_check_song` refuses a revision whose `supersedes` is not an earlier retained record. Removing a middle revision leaves its successor `supersedes` an identity that no longer exists; rewriting `supersedes` would **rewrite historical supersession**, which T6 must not do.
3. **Candidate lineage.** A candidate's `based_on` must name a retained revision; removing it would orphan the candidate or require rewriting it.
4. **Export identity and archives.** `export_identity` and the format 2 `profiles` list bind `revision_id`, `index`, `supersedes` and `state`. An archive taken before the removal describes a lineage the store no longer has; restore and reconciliation compare logical identities, so the removal needs a defined meaning for "the archive holds a revision the store deliberately dropped".
5. **No tombstone representation is accepted.** ADR 0043 defines none, and T6 may not introduce undocumented tombstones or shadow metadata.
6. **A bounded dead end today.** A song at 16 approved revisions (retired ones count) refuses another approval with guidance to remove an unpinned revision, which does not yet exist. Retiring does not free a slot.

## Alternatives

- **A. Remove only the newest unpinned revisions ("undo latest approval").** Keeps indexes consecutive and `supersedes` valid. Reuses a number later, so numbering is not stable; cannot reclaim an older retired revision. Rejected as the primary design; may be offered later as a narrow convenience only if the number reuse is accepted.
- **B. Explicit lineage gaps (recommended).** A per-song monotonic `next_index` is persisted; retained revisions keep their original `index` (strictly increasing, gaps allowed); a revision whose predecessor was removed keeps its `supersedes`, and a bounded, documented `removed` list (revision identity, former index, removal generation; at most the per-song revision limit entries, oldest dropped only when none of it is referenced) states honestly that the predecessor was removed on purpose. Nothing is renumbered, reassigned, rewritten or fabricated. Requires a catalog format 2 field addition and a Full archive timing-block addition (both optional and absent when nothing was ever removed, so every existing store and archive stays byte-identical), a new strictness rule in the decoder and a defined restore meaning (a restored lineage with gaps is restored with the same gaps; removed revisions are never resurrected by a merge).
- **C. Never remove; raise the limit.** Keeps all contracts. Does not reclaim storage, and a larger bound changes accepted limits (D1, D2), which T6 may not do.
- **D. Re-baseline: export, remove everything but the current revision and restore as a new lineage.** Rewrites history and identities. Rejected.

## Recommendation

Adopt **B**, with these preconditions for any removal (all revalidated at commit, none overridable by an acknowledgement): the revision is retired or superseded and **not the current approved revision**; **no retained build pins it** (active, previous or other); **no pending transaction**; a **verified Full backup** of the song as it is now carries the revision (single receipt, never a combination; Performance coverage is not enough); explicit operator selection in MANAGEMENT with the established review and confirmation and the extra acknowledgement that approved musical knowledge is being deleted; and reporting of the actual freed bytes (documents shared with a pinned revision stay and are not promised).

## Consequences

- **Storage management.** Retired, unpinned revisions become reclaimable and the 16-revision dead end disappears; shared documents are still freed only when no root remains (the T6 review rule applies unchanged).
- **Archive compatibility.** Additive and optional; format 1 and every existing format 2 archive stay valid and byte-identical for a song that never removed a revision; an older release refuses a store or archive that uses the new field rather than misreading it (consistent with ADR 0043's one-way transition).
- **Operator workflow.** An explicit, separate, reviewed removal after a verified Full backup; never automatic, never after an age or a warning threshold.
- **Blocks.** Only this capability. The T6 retention view, working-data reclamation and grouped backup presentation do not depend on it.

## Validation (when accepted)

Decoder and restore tests for gaps and for byte-identity of unaffected stores and archives; negative controls for index reuse, `supersedes` rewriting and resurrection by restore; the reclamation review tests of the T6 record extended to a revision selection; archive golden fixtures unchanged.
