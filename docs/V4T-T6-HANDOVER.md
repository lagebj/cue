# V4T-T6 handover: timing retention, reclamation and operator visibility

Status: implemented in PR 40 (software evidence only), **remediated twice**: after the independent review of the first commit (874105b; F01 to F08) and of e8fbeda (F09 to F14, below). Decision records: [ADR 0043 "T6 implementation record" and "PR 40 remediation record"](adr/0043-timing-profile-persistence-and-archive-compatibility.md), [ADR 0046](adr/0046-individual-approved-timing-revision-removal-and-stable-lineage.md) (D-T6-1, Accepted 2026-12-29), [ADR 0047](adr/0047-timing-aware-complete-song-archival.md) (D-T6-2, Accepted 2026-12-29). Scenarios: `features/v2/assets-and-storage.feature` and `backup-and-archival.feature` (sections "V4T-T6").

## Is T6 complete?

**Complete in software, through the production controller boundary:** the per-song retention view (every retained song reachable by `inspect.timing_retention`), reviewed and confirmed reclamation of working timing data as a storage job outside the arbitration lock, reviewed removal of an individual approved revision with an explicit lineage (D-T6-1), timing-aware complete song archival protected by one verified Full backup (D-T6-2), per-obligation coverage, capacity-aware grouped backup planning with measured diagnostics, and the logical restore and recoverability contracts (F08).

**Not delivered, deliberately:** (1) **production wiring of the controller storage provider on the deployed appliance** (the provider takes the backup service, as in the tests; the appliance entry point is unchanged and no deployment was made, so removal capabilities report what the wired provider can do and nothing on the appliance was exercised); (2) the Android presentation (V11); (3) every hardware row (USB media, FAT32/exFAT allocation, power loss, ENOSPC, clean-appliance restore A117, A21, A22) is **NOT RUN**; (4) CR1 to CR5; (5) any adaptive timing playback (O7 gate unchanged).

## Findings and owner decisions: resolution matrix

| ID | Resolution | Key evidence |
|---|---|---|
| F01 coverage conflated | `inventory.coverage` returns the playback and editing receipts and per-profile verdicts; the view states playback, editing, approved-revision, Performance and Full coverage independently, by logical identity | `test_storage_timing_view.ObligationCoverage` (4) |
| F02 failed cleanup reported complete | operation-owned outcome, measured per-document result, `partly_removed`, unrelated maintenance separated, no shared `last_removal` | `test_storage_timing_controller` (failure injection) |
| F03 contradictory grouped plan | capacity-aware groups, 16-entity limit, cumulative fit stated separately, never fewer songs for a published performance, one snapshot and one destination observation | `test_backup_plan_presentation.CapacityAwareGroups` (7) |
| F04 executor inside the lock | `BackupService.start_timing_removal`: admission only under the lock, work in the storage job | stalled-lock proof in `test_storage_timing_controller` |
| F05 diagnostics dropped | code, dimension, measured, limit and excess kept; `PERFORMANCE_SEMANTICS_UNREPRESENTABLE` reaches the controller response | `test_backup_refusal_controller` (2) |
| F06 64-song ceiling | stable generation-fenced paging, all 512 songs manageable, stale cursor `REVIEW_STALE` | `test_storage_timing_paging` (11) |
| F07 eligibility / availability / executability | three separate facts; provider capabilities propagate (`timing.management`) | view and controller tests |
| F08 T5 contracts | `restore_presentation`, `recoverability_presentation`, association lists, reason registry | `test_backup_logical_contract` (9) |
| D-T6-1 | ADR 0046 Accepted; lineage with explicit gaps; catalog and archive format 3 only when a gap exists; reviewed removal through the controller storage job | `test_store_timing_lineage` (17), `ApprovedRevisionRemoval` (7) |
| D-T6-2 | ADR 0047 Accepted; the unconditional `HAS_TIMING_KNOWLEDGE` archive blocker is replaced by Full-receipt protection | `test_storage_timing_archival` (6) |

### Before and after reproductions (same scripts on 874105b and on this branch; real temporary stores, a simulated medium)

```
== BEFORE 874105b
CASE1 song backup: {'state': 'partial', 'covers_playback': False, 'covers_editing': False, 'not_covered': ['editable', 'timing']}
CASE1 pinned revision backup: {'obligation': 'playback', 'covered': False, 'recovery': 'partial'}
CASE3 groups: [(['alpha', 'beta'], False)] complete= True presentation.complete= False
CASE2 reported: physical='complete' removed=1 on_disk_after=n/a
CASE4 reclamation entered=True; waits while a 1.5s reclamation ran: {'inspect.status': 1.21, 'snapshot': 0.0, 'physical STOP': 0.0}
== AFTER HEAD
CASE1 song backup: {'state': 'partial', 'covers_playback': True, 'covers_editing': False, 'not_covered': ['editable', 'timing']}
CASE1 pinned revision backup: {'obligation': 'playback', 'covered': True, 'recovery': 'partial'}
CASE3 groups: [(['alpha'], True), (['beta'], True)] complete= True presentation.complete= True
CASE2 reported: physical='pending' cleanup=mappingproxy({'failed': True, 'reason': 'CLEANUP_FAILED'}) removed=1 awaiting_cleanup=1
CASE4 waits while a 1.5s reclamation ran: {'inspect.status': 0.0, 'snapshot': 0.0, 'physical STOP': 0.0}
```

1. Performance coverage: before, a verified Performance backup of the pinned revision left it `covered: False`; after, `covered: True` while the song stays `partial` and editing is not covered.
2. Cleanup failure: before, an object that could not be unlinked still produced `physical='complete'`; after, `pending` with `CLEANUP_FAILED`, one document counted as awaiting cleanup.
3. Grouped planning: before, one group the destination could not hold with `complete: True` beside `presentation.complete: False`; after, two groups that each fit, one meaning of `complete`.
4. Lock: before, an unrelated `inspect.status` waited 1.21 s behind a 1.5 s reclamation; after, 0.00 s (the job runs outside the lock).

## Second remediation (F09 to F14; review of e8fbeda)

| ID | Root cause | Correction | Files | Regression tests |
|---|---|---|---|---|
| F09 | the job re-derived a confirmed reset's membership from the latest snapshot and adopted any new generation | the reviewed records, documents and association are frozen at admission (`_freeze`); a later snapshot only validates; only the generation this operation produced is accepted; a changed reset is refused entire | `cue/backup/service.py` | `test_storage_timing_integrity.F09` (8) |
| F10 | the Full-backup rule lived only in the review; `remove_revision` trusted `authorised` | `remove_revision(covered_by=)` re-proves the one coverage evaluator under the store mutex; a claim never bypasses it; the reviewed receipt travels with the job | `cue/store/timing_ops.py`, `cue/storage/timing_review.py` | `F10` (13); `tests/removalrig.py` makes real evidence |
| F11 | markers were compacted only by `remove_revision` | `timing_records.canonical` at every accepted mutation, before the strict validator | `cue/store/timing_records.py`, `timing_ops.py` | `test_store_timing_lineage_integrity` |
| F12 | the archive block required a lineage to name a song with another record | a lineage names its song; lineage-only is retained state through backup, restore, archival | `cue/archive/timing_block.py` | `LineageOnly` (9) |
| F13 | an absent live song was read as an unused identity | tombstones name the recovering archive; older archives restore as copies; one bounded summary tombstone when history is compacted | `cue/store/evidence.py`, `store.py`, `cue/backup/service.py` | `test_backup_archived_identity` (12) |
| F14 | one flag stood for playback, performance and "full" coverage | separate obligations; per revision by Full and by Performance archive; per published build (`inventory.build_coverage`); receipts record the build they carry | `cue/storage/inventory.py`, `cue/store/timing_retention.py`, `evidence.py` | `test_storage_timing_recovery_obligations` (10) |

### Before and after reproductions (same script on e8fbeda and on this branch)

```
== BEFORE e8fbeda
F09: outcome=removed stopped_because=None observations of beta left=0 (2 = the unreviewed one survived)
F10: direct store removal WITHOUT any backup evidence: REMOVED (revisions left=1)
F11: discard of the last referencing candidate: STORE_CORRUPT
F12: full backup of the lineage-only song: AssertionError  {'job': 'e4e7858b-d2fa-417b-9336-54c9443401a7', 'kind': 'backup', 'sta
F13: older archive A restore plan action=restore reason=None; 'alpha' recreated under the archived identity=True; revisions of alpha=[1, 2]
F14: song-only Full backup, one published build pinning the revision: obligations.published_performance=True; per-build recoverable=not reported
== AFTER HEAD
F09: outcome=partly_removed stopped_because=REVIEW_STALE observations of beta left=2 (2 = the unreviewed one survived)
F10: direct store removal without any backup evidence: REFUSED FULL_BACKUP_REQUIRED (revisions left=2)
F11: discard of the last referencing candidate: OK, marker=None, high-water mark=3
F12: full backup of the lineage-only song: ok=True
F12: restored on a clean store; next revision number = 2
F13: older archive A restore plan action=copy reason=ARCHIVED_SONG_NEWER_STATE_EXISTS; 'alpha' recreated under the archived identity=False; revisions of alpha=-
F14: song-only Full backup, one published build pinning the revision: obligations.published_performance=None; per-build recoverable=[False]
```

**Field changes V11 must use (T6-new fields, never released):** `backup.performance_coverage` and `backup.full_coverage` are gone; use `backup.playback_covered_by_archive_profile{performance, full}` (playback only), `backup.complete_song_recovery` (one verified Full backup of the whole current state), `backup.working_timing_recovery`, `backup.obligations{song_playback, complete_song_recovery, editable_material, working_timing_knowledge, approved_revisions:'per_revision', published_performances:'per_build'}`; per revision `backup.covered_by_full_archive` and `backup.covered_by_performance_archive`; per published build `published_performances.builds[]{build, active, previous, uses_timing, recoverable, covered_by_archive_profile, recovery_evidence}`. `inspect.restore_plan` rows may carry `reason` `ARCHIVED_SONG_NEWER_STATE_EXISTS`, `ARCHIVED_STATE_UNPROVEN` or `ARCHIVE_HISTORY_COMPACTED` (the identity is restored as an independent copy). A removal job may stop with `FULL_BACKUP_REQUIRED` or `REVIEW_STALE` and always reports the exact prefix.

**Remaining software limitations.** The archived-identity decision is made by the service at planning and execution (the plan identity binds it); the store's `commit_library` is not told which archive a restore came from. One Full receipt covers one approved-revision removal (the removal changes the state the receipt covers), so removing several revisions needs a fresh Full backup between them. Hardware, USB media and clean-appliance restore (A117, A21, A22) are NOT RUN. T6 is complete in software; it is not hardware-qualified.

## Integrity remediation (F17 and F18; review of 08b14f1)

| Finding | Root cause | Correction | Files | Regression tests |
|---|---|---|---|---|
| F17 loss of archival evidence resets identity protection | history completeness was inferred only from the evidence that remained readable, so a lost, replaced, recreated or quarantined evidence directory read as a complete, EMPTY history; `open` recreated a missing directory before the scanner could see it | the **archival ledger**: the authoritative, durable record of which identities were archived and by which archive, stored in the timing section of the catalog and committed ATOMICALLY with every archival (no ordering dependency on evidence writes; the catalog is the one commit point). It is created complete and empty by the explicit timing transition, advanced by each archival, bounded (512 identities; older ones are summarised by `truncated`, so an unseen identity is unprovable, never unused). Original-identity restore is proven only when the ledger names exactly this archive. A missing evidence directory is loss (visible as unreadable that session, never a clean empty history), and evidence unreadability keeps its F15 protection. A store that predates the ledger is never declared complete: it falls back to the F13/F15 evidence rules, and its first archival seeds the ledger from readable evidence, truncated unless that evidence is trustworthy | `cue/store/timing_records.py`, `store.py`, `timing_ops.py`, `evidence.py`, `cue/backup/service.py` | `test_backup_archival_ledger` (21 own tests; the F15 suite also re-runs under it) |
| F18 inspection failure read as reclamation | `os.path.exists` returns False for EIO, EACCES, ESTALE and an unavailable parent, so the final accounting counted an unreadable document as removed | `fsio.inspect_file`: one `lstat` (never following links) giving present / absent / unknown / unexpected; ABSENT only when ENOENT AND the parent is positively a directory. Baseline, intermediate observations and final reconciliation all use it and none can raise past a metadata commit. Unknown or unexpected final state is neither removed nor pending: it is `unverified`; an unknown baseline invents no size; bytes that may belong to an unverified document are never relabelled as unrelated maintenance (`unrelated_maintenance` is null and `diagnostics.attribution` is `uncertain`) | `cue/store/fsio.py`, `cue/backup/service.py` | `test_storage_timing_inspection_failure` (15) |

### Reproductions (same script on 08b14f1 and on this branch)

```
== BEFORE 08b14f1
A  missing evidence directory: history=complete plan from backup A: action=restore reason=None; original identity recreated=True; removed revision 1 returned=True
B  step 8: history after corruption=unreadable
B  quarantined tombstone: history=complete plan from backup A: action=restore reason=None; original identity recreated=True; removed revision 1 returned=True
C  inspection EIO: on disk afterwards=True (allocated 4096 bytes); reported: reclaimed_bytes=4096 documents_removed=1 awaiting_cleanup=0 unverified=n/a physical=complete cleanup={'failed': False, 'reason': None}
== AFTER
A  missing evidence directory: history=complete plan from backup A: action=copy reason=ARCHIVED_SONG_NEWER_STATE_EXISTS; original identity recreated=False; removed revision 1 returned=False
B  step 8: history after corruption=unreadable
B  quarantined tombstone: history=complete plan from backup A: action=copy reason=ARCHIVED_SONG_NEWER_STATE_EXISTS; original identity recreated=False; removed revision 1 returned=False
C  inspection EIO: on disk afterwards=True (allocated 4096 bytes); reported: reclaimed_bytes=0 documents_removed=0 awaiting_cleanup=0 unverified=1 physical=unverified cleanup={'failed': True, 'reason': 'PHYSICAL_STATE_UNVERIFIED'}
```

**Why the state is now established positively.** Before, "complete" meant "I found nothing wrong", and "removed" meant "I could not find it". Now identity safety is proven by a record that was committed in the same atomic step as the archival and that the evidence directory cannot erase, and physical removal is proven only by a successful `lstat` that returned ENOENT under a verified parent directory. Anything else is stated as unknown.

**Operator-visible changes.** `physical` may be `unverified` and `cleanup.reason` may be `PHYSICAL_STATE_UNVERIFIED`; `selection.documents_unverified` is additive; `unrelated_maintenance.bytes/objects` are null when attribution is uncertain (see `diagnostics.attribution`). Restore rows may state the existing reasons; a missing evidence directory reads `ARCHIVE_EVIDENCE_UNREADABLE` for that session. The Android display application does not consume the removal result (V11 is not started), so no Android change was needed; the ZenPad contract is documented here and in the controller protocol.

**Compatibility.** The ledger is an optional key of the timing section (absent = byte-identical to before for every store that predates it); the explicit timing transition now writes the empty ledger (the one intended change to the transition's bytes, `test_store_timing_format` updated for exactly that key). Non-timing stores (frozen V4.3) are untouched.

**Limitations.** (1) A pre-ledger timing store whose evidence was lost BEFORE its first archival cannot be proven: it is as safe as the F13/F15 evidence rules and becomes ledger-protected from its first archival. (2) The ledger is as trustworthy as the catalog (a catalog replaced by an older copy loses later archivals; the catalog's own integrity checks apply). (3) Software, simulated-medium and fault-injection (real process death at `archive.catalog.before`, `catalog.written`, `catalog.renamed`) verification only; hardware, real USB, FAT32/exFAT, power loss, real ENOSPC and clean-appliance acceptance (A117, A21, A22) are NOT RUN.

## Final remediation (F15 and F16; review of c043027)

| Finding | Root cause | Correction | Files | Regression tests |
|---|---|---|---|---|
| F15 fail-open restore when archival evidence is unreadable | an unreadable evidence document was only logged and the history was then read as EMPTY, so an identity with no readable tombstone looked unused; compaction also dropped individual tombstones without checking that the replacement summary was durable, and the archival tombstones' durability was not confirmed before the catalog commit | unreadable (document, stray entry, unlistable or over-bound directory) and unconfirmed history are explicit states (`evidence_history`: complete / unreadable / unconfirmed, visible after restart); the one pure verdict `archived_identity_verdict` is used by planning, execution AND the store commit (`commit_library(archive_identity=)`, re-reading the evidence under the store mutex, so evidence changes that do not advance the generation are caught); under unreadable or unconfirmed history every identity restores only as an independent copy (or is skipped), even when an older tombstone is readable; compaction drops nothing unless the summary is durable and replaces the old summary only after the new one is; archival tombstones are confirmed durable before the catalog commits | `cue/store/evidence.py`, `store.py`, `errors.py`, `cue/backup/service.py`, `presentation.py` | `test_backup_archived_identity_evidence` (20) |
| F16 batch reclamation reported per step | per-step observations were summed: a document awaiting cleanup after step 1 and reclaimed by step 2's recovery was counted pending, and its bytes became "unrelated maintenance" | one baseline of the reviewed selection's unique documents before the first mutation, one read-only reconciliation of the final state (removed, retained by a root, pending, already absent), unrelated maintenance = what the recoveries freed beyond the selection; `cleanup` and `physical` describe the CURRENT obligation; the history of failures that occurred is a `diagnostics` entry only | `cue/backup/service.py` | `test_storage_timing_removal_accounting` (17) |

### Reproductions (same script on c043027 and on this branch)

```
== BEFORE c043027
F15: restart problems=['EVIDENCE_UNREADABLE'] history=n/a (no such state)
F15: plan from backup A: action=restore reason=None
F15: original identity 'alpha' recreated=True; revisions under it=[1, 2]; independent copies=0
F16: on disk afterwards: [False, False] (False = absent)
F16: reclaimed_bytes=4096 documents_removed=1 awaiting_cleanup=1 unrelated_bytes=4096 physical=pending cleanup={'failed': True, 'reason': 'CLEANUP_FAILED'}
== AFTER HEAD
F15: restart problems=['EVIDENCE_UNREADABLE'] history=unreadable
F15: plan from backup A: action=copy reason=ARCHIVE_EVIDENCE_UNREADABLE
F15: original identity 'alpha' recreated=False; revisions under it=-; independent copies=1
F16: on disk afterwards: [False, False] (False = absent)
F16: reclaimed_bytes=8192 documents_removed=2 awaiting_cleanup=0 unrelated_bytes=0 physical=complete cleanup={'failed': False, 'reason': None}
```

**Operator-visible changes.** `inspect.restore_plan` rows may state `ARCHIVE_EVIDENCE_UNREADABLE` or `ARCHIVE_EVIDENCE_UNCONFIRMED` (restored as an independent copy; a store-level `ARCHIVED_IDENTITY_REFUSED` between review and commit is reported as `PLAN_STALE`). A removal result gains an additive `diagnostics` object (`cleanup_failures_during_execution`, `unrelated_cleanup_outstanding`, `recovery_report_missing`); `physical`, `cleanup` and `selection` now describe the final state of the whole operation. No other contract changed.

**Limitations.** Unreadable evidence is never repaired or deleted automatically: while an entry cannot be read, restores of archives on that appliance are offered as copies (the operator can still recover everything; removing or restoring the damaged entry and restarting returns the history to complete). The archived-identity check still depends on evidence the store itself wrote; a medium-only restore onto an appliance whose evidence directory was wiped entirely is indistinguishable from a clean appliance. Software, simulated-medium and fault-injection (real process death at evidence boundaries) verification only; hardware, USB, FAT32/exFAT, power-loss, ENOSPC and clean-appliance acceptance (A117, A21, A22) are NOT RUN.

## Decisions as implemented (see the ADRs for the full record)

- **Compatibility.** A store or archive that never removed a revision is byte-identical to before (catalog formats 1 and 2, archive formats 1 and 2, fingerprints, golden fixtures). Catalog format 3 and archive format 3 exist only with a lineage gap; an older release refuses them as unsupported without altering anything. A Performance archive never carries a lineage. A clash on restore is always a copy with a new song identity, so a removed revision is never resurrected into an existing lineage.
- **Bounded.** Markers only while a retained record names them (at most 16 + 4 per song); the high-water mark prevents reuse; 35 approve-and-remove cycles past the 16-revision bound stay bounded. No limit was raised.
- **Not automatic.** A backup never removes anything; an approved revision or a song is removed only by an explicit, reviewed, separately confirmed MANAGEMENT operation. No acknowledgement overrides a protection.

## Tests edited by this remediation (please confirm)

Existing tests were changed only where an accepted contract changed; each keeps an equivalent negative:

- `tests/test_v2_timing_persistence_spec.py` (first T6 commit): "T6 is unauthorised and not started" became "T6 is owner-assigned and implemented in its own PR".
- `tests/test_storage_timing_review.py`: the executor is now a thin adapter over the production `BackupService.start_timing_removal`; the provider is built with `backup=`.
- `tests/test_storage_timing_view.py`: `removal.available` is `eligible`; the "no approved revision is ever offered" test became the D-T6-1 eligibility test.
- `tests/test_archive_timing_adversarial.py`: format 3 is now a known format; format 4 is the first unsupported one; format 3 without a lineage is refused.
- `tests/test_store_timing_pin_retention.py`, `tests/test_store_timing_admission.py`: `HAS_TIMING_KNOWLEDGE` became `TIMING_KNOWLEDGE_NOT_COVERED_BY_FULL_BACKUP` (D-T6-2); the refusal without a covering Full backup is still asserted. The separate library-edit guard (`SONG_REMOVED`, reason `HAS_TIMING_KNOWLEDGE`) is unchanged.
- `tests/test_store_timing_lineage.py`, `tests/test_storage_timing_archival.py` (second remediation): removals now need a REAL verified Full backup (`tests/removalrig.py`); direct `remove_revision` calls pass the receipt it returns. `tests/test_storage_timing_view.py` uses the renamed coverage fields.
- `tests/test_store_library.py`: the first unknown catalog format is now 4 (3 is the lineage catalog; a format 3 catalog without a lineage is refused as corrupt by `test_store_timing_lineage`).
- Test doubles of `Measure` gained `excesses()`.

## What V11 (the ZenPad) consumes

All of it is read-only data on **existing** operations plus one new read-only inspection; nothing is a new transport.

- `inspect.library` field `timing` and `songs[].timing`: present `unavailable`, an empty section and an absent song differently; `more_via: inspect.timing_retention`; `removal_of_approved_revisions` (decision, `lineage: explicit_gaps`, `automatic: false`, `numbers_reused: false`, `requires`); `timing.management` (`capabilities`, `transaction_active`, `executable_now`, `wiring`).
- `inspect.timing_retention` (optional `cursor`, `song_id`): pages of 32 songs; a malformed cursor is `SELECTION_INVALID`, a cursor from another generation `REVIEW_STALE` (restart from the first page).
- Per song: `working` (`removal.eligible`, `reasons`, `reset_handle`, `association` with `stale`, `unreconstructable`, `ambiguous`, `contextual`, `structure_not_retained`), `approved.revisions[]` (`removal.eligible`, `reasons`, `handle`, `build_dependencies`, `candidate_dependencies`, `requires`, `backup.covered_by_full_archive`, `backup.covered_by_performance_archive`), `backup` (see "Field changes" above), `published_performances.builds[]`, `storage`.
- Reclamation: `inspect.storage_review` (disposition `remove`) with `tw-`, `tr-` or `tv-` handles (approved revisions are reviewed alone), then `storage.remove`; archival: disposition `archive` then `storage.archive`. MANAGEMENT only, two confirmation stages for approved-knowledge removal. The job result (`inspect.transaction`) states `outcome` (`removed`, `partly_removed`, `refused`), `selection` (estimated and actual bytes, documents removed, retained shared, awaiting cleanup), `physical`, `cleanup`, `unrelated_maintenance`, `stopped_because`, `approved_revisions_removed`.
- Backup: `inspect.backup_plan` `presentation`, `recoverability_presentation` and, for a Full setlist that cannot be one archive or one destination, `grouped.presentation` (`groups[]`, `oversized_songs[]`, `songs_too_large_for_destination`, `complete`, `all_groups_fit_together`, `each_group_is_a_separate_approved_backup`, `capacity_rechecked_before_each_group`). Constraint codes: `ARCHIVE_LIMIT_<DIMENSION>`, `DESTINATION_TOO_SMALL`, `DESTINATION_SPACE_UNKNOWN`, `DESTINATION_UNUSABLE`, `NOT_RECOVERABLE_BY_THIS_ARCHIVE` (with per-song `CAPABILITY_PROVENANCE_NOT_CARRIED` or `_DIFFERS`), `PERFORMANCE_CANNOT_BE_SPLIT`, `PERFORMANCE_SEMANTICS_UNREPRESENTABLE` (a controller refusal with the full `result`). Message strings are not contractual; codes are.
- Restore: `inspect.restore_plan` field `presentation` (`recovery.kind` `full_song_recovery` or `performance_recovery`, `format`, `carries_timing_records`, `lineage_gaps`, per song `outcome`, `refusal{code,kind,summary}`, `associations[]`, `revision_numbering[]` with `exact_reconstruction: false`, `reduced_selection`).
- **V11 must not implement any backup, recovery, retention or storage policy**: render the fields above and send the existing operations. Remaining for V11: the screens, the wording of the two confirmations and the removal result, and showing the unrepresentable-performance refusal text.

## Dependencies for later waves

CR1 to CR5 are untouched. Creative dependency export, adaptive timing playback, production wiring and every hardware qualification are separate steps. Owner decisions still open: none from T6; the hardware qualification of USB backup, restore and archival remains NOT RUN.

## Example management responses (real output of the production code over a real temporary store and a simulated medium)

**1. A song with rehearsal observations (no backup yet)**

```json
{
  "rehearsal_observations": {
    "count": 2,
    "limit": 12,
    "stored_bytes": 3304,
    "items": [
      {
        "number": 1,
        "handle": "tw-e3a4a363258384924da580b8",
        "stored_bytes": 1652
      },
      {
        "number": 2,
        "handle": "tw-f014fa06a1f6699578ac07e3",
        "stored_bytes": 1652
      }
    ]
  },
  "association": {
    "state": "none",
    "cues": 0,
    "active": false,
    "stale": [],
    "unreconstructable": [],
    "ambiguous": [],
    "contextual": [],
    "structure_not_retained": []
  },
  "removal": {
    "eligible": true,
    "reasons": [],
    "estimated_freed_bytes": 3304,
    "covered_by_verified_backup": false,
    "removes_approved_knowledge": false,
    "preselected": false
  },
  "backup": {
    "state": "missing",
    "covers_playback": false,
    "covers_editing": false,
    "not_covered": [
      "editable",
      "playback",
      "timing"
    ]
  }
}
```

**2. Approved revisions before a Full backup (3 current, 2 retired and unpinned, 1 pinned by a retained build)**

```json
[
  {
    "revision": 3,
    "current": true,
    "used_by_published_performances": 0,
    "protected_because": [
      "APPROVED_KNOWLEDGE_IS_RETAINED",
      "CURRENT_APPROVED_PROFILE"
    ],
    "backup": {
      "obligation": "editing",
      "covered": false,
      "recovery": "missing"
    },
    "removal": {
      "eligible": false,
      "reasons": [
        "CURRENT_APPROVED_REVISION",
        "FULL_BACKUP_REQUIRED"
      ],
      "estimated_freed_bytes": 0,
      "covered_by_verified_full_backup": false,
      "build_dependencies": []
    }
  },
  {
    "revision": 2,
    "current": false,
    "used_by_published_performances": 0,
    "protected_because": [
      "APPROVED_KNOWLEDGE_IS_RETAINED"
    ],
    "backup": {
      "obligation": "editing",
      "covered": false,
      "recovery": "missing"
    },
    "removal": {
      "eligible": false,
      "reasons": [
        "FULL_BACKUP_REQUIRED"
      ],
      "estimated_freed_bytes": 0,
      "covered_by_verified_full_backup": false,
      "build_dependencies": []
    }
  },
  {
    "revision": 1,
    "current": false,
    "used_by_published_performances": 1,
    "protected_because": [
      "APPROVED_KNOWLEDGE_IS_RETAINED",
      "USED_BY_PUBLISHED_PERFORMANCE"
    ],
    "backup": {
      "obligation": "playback",
      "covered": false,
      "recovery": "missing"
    },
    "removal": {
      "eligible": false,
      "reasons": [
        "USED_BY_PUBLISHED_PERFORMANCE",
        "FULL_BACKUP_REQUIRED"
      ],
      "estimated_freed_bytes": 0,
      "covered_by_verified_full_backup": false,
      "build_dependencies": [
        "e6b92e1f-538e-4c69-b6da-83471d80f6f8"
      ]
    }
  }
]
```

**3. The same revisions after one verified Full backup of the song as it is now (revision 2 becomes eligible; 3 and 1 stay protected)**

```json
[
  {
    "revision": 3,
    "current": true,
    "used_by_published_performances": 0,
    "protected_because": [
      "APPROVED_KNOWLEDGE_IS_RETAINED",
      "CURRENT_APPROVED_PROFILE"
    ],
    "backup": {
      "obligation": "editing",
      "covered": true,
      "recovery": "full"
    },
    "removal": {
      "eligible": false,
      "reasons": [
        "CURRENT_APPROVED_REVISION"
      ],
      "estimated_freed_bytes": 0,
      "covered_by_verified_full_backup": true,
      "build_dependencies": []
    }
  },
  {
    "revision": 2,
    "current": false,
    "used_by_published_performances": 0,
    "protected_because": [
      "APPROVED_KNOWLEDGE_IS_RETAINED"
    ],
    "backup": {
      "obligation": "editing",
      "covered": true,
      "recovery": "full"
    },
    "removal": {
      "eligible": true,
      "reasons": [],
      "estimated_freed_bytes": 1965,
      "covered_by_verified_full_backup": true,
      "build_dependencies": []
    }
  },
  {
    "revision": 1,
    "current": false,
    "used_by_published_performances": 1,
    "protected_because": [
      "APPROVED_KNOWLEDGE_IS_RETAINED",
      "USED_BY_PUBLISHED_PERFORMANCE"
    ],
    "backup": {
      "obligation": "playback",
      "covered": true,
      "recovery": "full"
    },
    "removal": {
      "eligible": false,
      "reasons": [
        "USED_BY_PUBLISHED_PERFORMANCE"
      ],
      "estimated_freed_bytes": 0,
      "covered_by_verified_full_backup": true,
      "build_dependencies": [
        "e6b92e1f-538e-4c69-b6da-83471d80f6f8"
      ]
    }
  }
]
```

**4. Review of removing revision 2 (inspect.storage_review): a separate confirmation of approved-knowledge removal is always required**

```json
{
  "operation": "remove",
  "executable": true,
  "requires_acknowledgement": true,
  "freed_bytes": 1965,
  "item": {
    "kind": "timing_revision",
    "eligible": true,
    "backup": "full",
    "removes": [
      "approved timing revision 2 (superseded; its number is never reused)"
    ],
    "remains": [
      "2 other approved timing revision(s) of this song; the current one is never removed",
      "every published performance and its timing pins",
      "rehearsal observations and working profiles",
      "rendered cues and song audio"
    ],
    "future_recovery": "The revision can be recovered only from the verified Full backup that covers it. This appliance keeps its number reserved, so a later revision never reuses it."
  }
}
```

**5. A grouped Full backup plan: each song fits the destination alone, the pair does not (two separate approved backups; one meaning of complete)**

```json
{
  "classification": "splittable_full_setlist",
  "complete": true,
  "all_groups_fit_together": false,
  "each_group_is_a_separate_approved_backup": true,
  "capacity_rechecked_before_each_group": true,
  "groups": [
    {
      "songs": [
        "alpha"
      ],
      "independent": true,
      "complete_on_its_own": true,
      "required_bytes": 184320
    },
    {
      "songs": [
        "beta"
      ],
      "independent": true,
      "complete_on_its_own": true,
      "required_bytes": 53248
    }
  ]
}
```

**6. A restore plan on a destination that has not enabled timing (stable per-song reason; the independent song is still restorable)**

```json
{
  "recovery": {
    "kind": "full_song_recovery",
    "format": 2,
    "carries_timing_records": true,
    "lineage_gaps": false,
    "restores_editable_material": true,
    "restores_published_performance": false
  },
  "reduced_selection": false,
  "independent_songs_restorable": [
    "beta"
  ],
  "enables_timing": false,
  "approves_anything": false,
  "starts_audio": false,
  "nothing_changed_by_planning": true,
  "songs": [
    {
      "song": "alpha",
      "outcome": "not_restored",
      "refusal": {
        "code": "TIMING_NOT_ENABLED",
        "kind": "destination",
        "summary": "Timing storage must be enabled on this appliance before this song can be restored; nothing was changed.",
        "detail": "Timing storage must be enabled before this song's timing knowledge can be restored."
      }
    },
    {
      "song": "beta",
      "outcome": "restored",
      "refusal": null
    }
  ]
}
```

## Owner decision after the merge (2026-12-29) and status

PR 40 was merged as 1f476e5. The owner then decided (recorded in [ROADMAP](ROADMAP.md) "Creative-store commissioning" and [V2-DECISIONS](V2-DECISIONS.md)) that the appliance has no operational creative or timing data to preserve, that migrating pre-ledger creative and timing data is **not required** for initial commissioning, that a fresh initialisation of the creative store is acceptable, and that the archival ledger must exist from the beginning of operational use and be preserved by every future upgrade. The remaining pre-ledger compatibility aspects of F17 and F19 are accepted as outside the initial commissioning requirements. **They are not fixed**, the reproductions in the F17 section above for a store that predates the ledger still describe the fallback behaviour (evidence rules, never "complete"), and no store was erased, migrated or initialised. F19 is cited by the owner; this handover records F01 to F18.
