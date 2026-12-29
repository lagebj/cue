# V4T-T6 handover: timing retention, reclamation and operator visibility

Status: implemented in its own PR (software evidence only). Decision record: [ADR 0043 "T6 implementation record"](adr/0043-timing-profile-persistence-and-archive-compatibility.md); open decision: [ADR 0046](adr/0046-individual-approved-timing-revision-removal-and-stable-lineage.md) (D-T6-1, Proposed). Scenarios: `features/v2/assets-and-storage.feature` and `backup-and-archival.feature` (sections "V4T-T6").

## Is T6 complete?

**Complete in software:** the per-song retention view, the reviewed and confirmed reclamation of working timing data, the recovery-coverage presentation (from the one coverage rule) and the backup-plan presentation.

**Not complete, deliberately:** (1) removal of an individual approved revision: **blocked by a contract conflict, owner decision D-T6-1 requested** (no approved revision is selectable, the view says why); (2) timing-aware song archival and removal: the `HAS_TIMING_KNOWLEDGE` protection is kept, because the replacement protection is not implemented for archival; (3) the Android presentation (V11); (4) every hardware row (NOT RUN).

## Specification conflicts and owner decisions required

| ID | Conflict | Needed |
|---|---|---|
| D-T6-1 | ADR 0043 section 7 promises explicit removal of unpinned approved revisions; the catalog and Full archive require contiguous indexes and `supersedes` naming a retained earlier record | Accept or amend ADR 0046 (recommended: B, explicit lineage gaps). Until then a song at 16 approved revisions cannot approve another and cannot make room. |
| (information) | Timing-aware song archival (`HAS_TIMING_KNOWLEDGE`) | Whether approved knowledge may leave the appliance with an archived song, and the per-obligation coverage proof; after D-T6-1 |

## What V11 (the ZenPad) consumes

All of it is read-only data on **existing** operations; nothing here is a new transport.

- `inspect.library` field `timing` (`capability`, `unavailable_because`, `retention_understood`, `songs[]`, `total_songs`, `truncated`, `bounded_by`, `storage`, `limits`, `removal_of_approved_revisions`, `automatic_removal: false`) and `songs[].timing` (`unavailable`/`none`/`knowledge`). Present `unavailable`, an empty section and an absent song differently.
- Per song: `working` (`rehearsal_observations`, `working_profiles`, `association`, `removal` with `reasons` and `reset_handle`), `approved.revisions[]` (identity, number, state, current, supersedes, builds using it, active/previous, `protected_because`, `backup`, `removal`, `technical`), `published_performances`, `backup` (`state` full|performance|partial|stale|missing|unrecoverable, `covers_playback`, `covers_editing`, `not_covered`, `unrecoverable_association`, `capability_provenance`), `storage`, `at_limit`.
- Reclamation: `inspect.storage_review` with disposition `remove` and the `tw-`/`tr-` handles, then `storage.remove` with the review id; MANAGEMENT only; two confirmation stages when the material is not covered by a single verified Full backup. The result states `metadata`, `physical`, `removed`, `not_removed`, `reclaimed_bytes` (actual allocated bytes), `estimated_bytes`, `documents_removed`, `reason`.
- Backup: `inspect.backup_plan` field `presentation` (`classification`, `constraints[]`, `binding`, `resolvable_by`, `capacity`, `nothing_written`, `summary`) and, for a Full setlist that cannot be one archive or one destination, `grouped.presentation` (`groups[]`, `oversized_songs[]`, `complete`, `performance_note`). Constraint codes: `ARCHIVE_LIMIT_<DIMENSION>`, `DESTINATION_TOO_SMALL`, `DESTINATION_SPACE_UNKNOWN`, `DESTINATION_UNUSABLE`, `NOT_RECOVERABLE_BY_THIS_ARCHIVE`, `PERFORMANCE_CANNOT_BE_SPLIT`, `PERFORMANCE_SEMANTICS_UNREPRESENTABLE`. The message strings are not contractual; the codes are. Also still to present (T5 carry-forward): `unrecoverable`, `CAPABILITY_PROVENANCE_*`, the association states, the grouped restore plan and the restore `admission` block.
- Remaining for V11: the screens themselves; the removal confirmation wording; the `PERFORMANCE_SEMANTICS_UNREPRESENTABLE` refusal text (it is raised before a plan exists and reaches the controller as a refusal, not as `presentation`; `presentation.refusal()` is the ready mapping); wiring a `WorkingTimingExecutor` into the production controller (the production controller has no executor today, so on the deployed appliance the capability reports unavailable).

## Dependencies for later waves

CR1 to CR5 are untouched. Creative dependency export, any approved-revision removal, any adaptive timing playback and every hardware qualification are separate steps.

## Example management responses (real output of the production code over a real temporary store and a simulated medium)

**1. A song with rehearsal observations and a candidate**

```json
{
  "song": "alpha",
  "rehearsal_observations": {
    "count": 2,
    "limit": 12,
    "stored_bytes": 3304
  },
  "working_profiles": {
    "count": 1,
    "limit": 3,
    "current_version": 1
  },
  "association": {
    "state": "current",
    "cues": 2,
    "active": false
  },
  "removal": {
    "available": true,
    "reasons": [],
    "reset_handle": "tw-cf96b13c6a71bfc4e827edd2",
    "estimated_freed_bytes": 4868,
    "frees_storage": true,
    "shared_with_other_working_bytes": 0,
    "protected_bytes": 0,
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
    ],
    "archive_kind": null,
    "unrecoverable_association": false,
    "capability_provenance": {
      "bound": false,
      "names": []
    }
  },
  "storage": {
    "logical_references": 3,
    "unique_documents": 3,
    "unique_bytes": 4868,
    "working_bytes": 4868,
    "approved_bytes": 0,
    "shared_bytes": 0,
    "protected_bytes": 0,
    "potentially_reclaimable_bytes": 4868,
    "reclaimable_now_bytes": 4868
  }
}
```

**2. A song with approved and pinned timing revisions** (the second revision is current; the first is pinned by a retained build)

```json
{
  "revisions": [
    {
      "revision": 2,
      "state": "approved",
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
        "available": false,
        "estimated_freed_bytes": 0,
        "reasons": [
          "REVISION_REMOVAL_AWAITS_LINEAGE_DECISION"
        ],
        "decision": "D-T6-1"
      }
    },
    {
      "revision": 1,
      "state": "approved",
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
        "available": false,
        "estimated_freed_bytes": 0,
        "reasons": [
          "REVISION_REMOVAL_AWAITS_LINEAGE_DECISION",
          "USED_BY_PUBLISHED_PERFORMANCE"
        ],
        "decision": "D-T6-1"
      }
    }
  ],
  "published_performances": {
    "using_timing": 1,
    "pinned_revisions": 1,
    "active": false,
    "previous": false
  }
}
```

**3. A song with eligible working-data reclamation** (`inspect.storage_review`, disposition `remove`)

```json
{
  "operation": "remove",
  "freed_bytes": 7996,
  "freed_backed_up_bytes": 0,
  "freed_not_backed_up_bytes": 7996,
  "executable": true,
  "requires_backup_acknowledgement": true,
  "preselected": [],
  "default_action": null,
  "blocked": [],
  "items": [
    {
      "kind": "timing_reset",
      "label": "Rehearsal knowledge of alpha",
      "eligible": true,
      "recovery": "missing",
      "covered_by_verified_backup": false,
      "ack_required": true,
      "reclaimable_bytes": 7996,
      "protected_bytes": 0,
      "frees_storage": true,
      "removes": [
        "2 rehearsal observation(s)",
        "3 working timing profile version(s)"
      ],
      "remains": [
        "2 approved timing revision(s); none is removed",
        "published performances and their timing pins are unchanged",
        "rendered cues and song audio are unchanged"
      ],
      "clears_working_association": true
    }
  ]
}
```

**4. A song protected by retained performance dependencies** (the same song: no approved revision is removable and a reset leaves them)

```json
{
  "revisions": [
    {
      "revision": 2,
      "protected": true,
      "protected_because": [
        "APPROVED_KNOWLEDGE_IS_RETAINED",
        "CURRENT_APPROVED_PROFILE"
      ],
      "removal": {
        "available": false,
        "estimated_freed_bytes": 0,
        "reasons": [
          "REVISION_REMOVAL_AWAITS_LINEAGE_DECISION"
        ],
        "decision": "D-T6-1"
      }
    },
    {
      "revision": 1,
      "protected": true,
      "protected_because": [
        "APPROVED_KNOWLEDGE_IS_RETAINED",
        "USED_BY_PUBLISHED_PERFORMANCE"
      ],
      "removal": {
        "available": false,
        "estimated_freed_bytes": 0,
        "reasons": [
          "REVISION_REMOVAL_AWAITS_LINEAGE_DECISION",
          "USED_BY_PUBLISHED_PERFORMANCE"
        ],
        "decision": "D-T6-1"
      }
    }
  ],
  "reset_review_remains": [
    "2 approved timing revision(s); none is removed",
    "published performances and their timing pins are unchanged",
    "rendered cues and song audio are unchanged"
  ],
  "automatic_removal": false
}
```

**5. A grouped backup plan with an oversized song**

```json
{
  "classification": "splittable_full_setlist",
  "groups": [
    {
      "songs": [
        "beta"
      ],
      "independent": true,
      "complete_on_its_own": true,
      "required_bytes": 53248
    }
  ],
  "oversized_songs": [
    {
      "song": "alpha",
      "constraints": [
        "ARCHIVE_LIMIT_DIGESTS",
        "ARCHIVE_LIMIT_CHUNKS"
      ],
      "binding": "ARCHIVE_LIMIT_DIGESTS",
      "resolvable_by": [
        "reduce_song_content"
      ],
      "in_any_group": false
    }
  ],
  "complete": false,
  "is_performance_backup": false,
  "capacity": {
    "allocation_unit_bytes": 4096,
    "allocation_basis": "reported",
    "free_bytes": 396942589952,
    "free_space_basis": "measured",
    "conservative": false
  },
  "summary": "Nothing was written: the selected backup cannot be completed safely."
}
```

**6. A backup limitation caused by an indivisible performance**

```json
{
  "classification": "indivisible_published_performance",
  "executable": false,
  "nothing_written": true,
  "summary": "Nothing was written: the selected backup cannot be completed safely.",
  "is_performance_backup": true,
  "resolvable_by": [],
  "constraints": [
    {
      "code": "ARCHIVE_LIMIT_CHUNKS",
      "kind": "archive_limit",
      "resolvable_by": []
    },
    {
      "code": "PERFORMANCE_CANNOT_BE_SPLIT",
      "kind": "performance",
      "resolvable_by": []
    }
  ],
  "binding": "PERFORMANCE_CANNOT_BE_SPLIT"
}
```
