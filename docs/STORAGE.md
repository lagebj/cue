# Storage policy and operator-facing storage contracts (ADR 0020, ADR 0031; V4.1)

Status: **Accepted contracts (owner, 2026-12-26), implemented in part as software.** Code: `cue/storage/`. Tests: `tests/test_storage_*.py`, `tests/test_investigations_v4.py`. Requirements: spec §11.5. Technology proposals (not accepted): [ADR 0036](adr/0036-durable-asset-and-metadata-persistence.md) (persistence), [ADR 0037](adr/0037-portable-directory-archive.md) (archive).

What exists in V4.1: measurement, health, categories, reservations, admission and the one limit rule shared with the USB cache; logical inventory, protection, reclamation review, revalidation and the post-backup review as pure functions; controller read-only inspections; and **simulated** destructive operations that report `unavailable` on the real appliance. What does **not** exist: durable persistence, immutable publication, activation, rollback, export, restore, archival and deletion (V4.2, V4.3), any ZenPad application, and any deployment. `cue.status` v1, the deployed ZenPad application, the root-only USB workflow, the cache layout and the `cache.*` keys are unchanged. Nothing here is hardware evidence.

## Two kinds of storage management

| Owner | Content | Behaviour |
|---|---|---|
| Appliance (technical housekeeping) | abandoned staging, incomplete writes, temporary files, obsolete cache generations (ADR 0007), bounded logs, explicitly disposable analysis, candidates and abandoned working material | automatic, unchanged, needs no display |
| Operator (musical retention) | retained songs, generated cues, retained captures and takes, editable arrangements, approved material, archived songs and setlists, instrument installations, synthesis assets, (later) AI models | only by explicit operator action; **never** removed because it was not used recently; no age or recency heuristic |

When storage cannot take new work the appliance refuses it, protects the performance material and says how space can be reclaimed. The operator never needs a shell.

## Measurement and health (`cue/storage/policy.py`)

One cheap `statvfs` reading by a **collector** (`Sampler.refresh`), never by GO, STOP, navigation, HID or a request handler. `Sampler.current` is O(1) and returns a reading only if it is at most 2 s old (the cue.status v1 / snapshot freshness rule); a failed, implausible, absent or stale reading is **UNKNOWN**, never zero use, unlimited space or a healthy state.

Percentages are of the **measured** capacity. Thresholds (owner-approved): below 85 % used NORMAL; from 85 % LOW; from 95 % CRITICAL, compared exactly (`used * 100 >= total * 85`) and displayed rounded down to 0.1 so a threshold is never shown as crossed when it was not. The protected reserve (`cache.min_free_bytes`) is authoritative: when physical `available` is at or below it the level is CRITICAL and admission is `restricted` immediately (cause `reserve`), whatever the percentage.

The indicator (`Health.indicator()`, returned by `inspect.storage`) separates the distinct quantities and is always non-blocking:

| Field | Meaning |
|---|---|
| `level` | NORMAL, LOW, CRITICAL, UNKNOWN |
| `used_percent`, `capacity_bytes` | of the measured filesystem |
| `free_bytes` | physical free space of the filesystem |
| `available_bytes` | what **new Cue work** may still use: filesystem `available` minus the reserve minus pending reservations, never negative |
| `reserve_bytes` | protected minimum free-space reserve |
| `pending_bytes` | peak bytes held for already admitted work |
| `admission` | `open`, `restricted` or `unknown`; `cause`: `reserve`, `percent`, `pending`, `measurement_unavailable` |
| `blocking` | always `false`: a warning is a persistent status indication, never a modal dialog, never an interruption of audio, never an obstruction of GO, STOP or navigation, never a deletion or archival |

The summary also reports Cue-managed bytes, **filesystem usage outside Cue's management** (flagged not reclaimable through Cue), protected material, reclaimable material and the disposable technical bytes the appliance cleans by itself. `cue.status` v1 is not extended; the future ZenPad shows the indicator from `inspect.storage` and applies the snapshot freshness rule to it.

## Categories, ceilings, reserve and admission (`cue/storage/ledger.py`)

Technical categories: `usb_cache`, `created`, `creative_working`, `published`, `instruments`, `synthesis`, `models`, `temporary`; a future category is registered with `Policy.with_category` and needs no engine, instrument or model. Ceilings are **limits, not allocations**, and none is approved except the existing cache limits (`max_total_bytes`, `max_setlist_bytes`); the global reserve is `min_free_bytes`. A stored asset belongs to exactly one category, so no byte is counted twice; the cache's staging and measurement files are presented under "Temporary and cache data", not twice.

| Operator category | Technical |
|---|---|
| Imported audio | `usb_cache` (generations) |
| Created songs and cues | `created` |
| Working drafts and retained takes | `creative_working` |
| Published performances | `published` |
| Instrument library, Synthesis assets, AI models | `instruments`, `synthesis`, `models` |
| Temporary and cache data | `temporary`, plus staging and measurements within the cache |
| System and other storage | measured used bytes minus everything Cue manages (not reclaimable through Cue) |

`Ledger.admit(Request(category, final_bytes, peak_bytes))` decides against a fresh reading, the item ceiling, the category ceiling (resident plus pending final bytes) and the reserve (physical available minus all pending **peak** bytes minus this peak), under one lock, and reserves on success so concurrent requests cannot oversubscribe. All failing reasons are listed with these stable codes: `STORAGE_STATE_UNKNOWN`, `RESERVE_WOULD_BE_BREACHED`, `CATEGORY_CEILING_EXCEEDED`, `ITEM_CEILING_EXCEEDED`, `CATEGORY_UNKNOWN`, `REQUEST_INVALID`, `TOO_MANY_PENDING`. `recheck` re-validates the reserve against a fresh reading while writing, so external filesystem growth stops the work safely. Nothing is reclaimed or evicted to make room. Bytes are bytes internally; `human()` formats GiB and MiB for presentation only. Shared content is charged once (`novel_bytes`).

The USB cache uses the same rule (`limit_shortfalls`, called by `CacheStore.reserve` and the measurement admission), `Policy.from_cache` derives the shared policy from the existing keys, and `CacheStore.breakdown()` gives the collector the cache's parts. Existing import, retention and cleanup behaviour is unchanged.

## Operator-facing entities and states (`cue/storage/inventory.py`, `view.py`)

A management device sees songs, setlists, drafts and backups, never paths, hashes, manifests or directories. States, decided by the appliance: `currently_in_use`, `in_current_performance`, `required_by_previous_performance`, `used_by_other_setlist`, `pinned`, `kept_for_editing`, `backed_up`, `partly_backed_up`, `changed_since_backup`, `not_backed_up`, `eligible_for_archival`, `archived_locally`. A song in any of the first five is protected: no confirmation overrides it. `kept_for_editing` informs and does not protect. The device never calculates eligibility.

Backup coverage counts only a **verified** receipt that names the song's **exact current revision**, judged on the digests it actually exported; failed, interrupted, cancelled, unverified and older-revision receipts never count, so a modified song never inherits evidence, and a Performance backup leaves editing material uncovered (`partly_backed_up`, `covers_editing: false`).

## Reclamation review (`cue/storage/review.py`)

`plan(inventory, 'archive' | 'remove', selection)` lists every selected item with its reasons, reports **physical** bytes freed by the whole selection (an asset is freed only when every holder is selected and eligible, so batch selection never double-counts and a shared asset is not reclaimed while another song needs it), selects nothing and offers no default action. `archive` is for songs (a record remains), `remove` for explicitly disposable candidates and working material (retained takes are protected here). `review_id` is a digest of everything the decision rests on. `revalidate` recomputes everything immediately before execution and returns `REVIEW_STALE`, `SELECTION_INVALID`, `ASSET_REFERENCED` (a protection, even after confirmation) or `BACKUP_ACKNOWLEDGEMENT_REQUIRED`. Created or approved content with no verified backup of its current revision needs the **separate acknowledgement** (the established doubled confirmation): imported-only songs need only the single confirmation.

## Post-backup review

`backup_summary` returns: the exported songs and revisions, the profile, the target label, the verification result, the exported size, the locally reclaimable size (eligible material only), the safe-removal status, `media: not_rechecked` (a receipt is history, not proof of the medium) and what the backup preserves (`playback only` for Performance). For a verified backup it offers `review_material_for_removal`, a shortcut into the separate archival workflow; for a failed, interrupted, cancelled or unverified one it offers nothing and no eligibility. `dismissable: true`, `preselected: []`, `default_action: null`: there is no automatic selection, no default deletion and no backup-and-delete combination. `review_from_receipt` limits the review to the songs and exact revisions the backup covers; protected songs stay protected and free nothing.

## Controller contract (extends ADR 0023; `cue/controller/operations.py`, `cue/controller/storage_capability.py`)

| Operation | Rows and guards | State today |
|---|---|---|
| `inspect.storage`, `inspect.storage_entities`, `inspect.storage_review`, `inspect.backup_review` | read-only, `inspect` permission, every mode including PERFORMANCE; bounded (64 entities, 16 ids); served from collector-fed memory: no scan, no hashing, no I/O, no arbitration-lock wait beyond the quick commit | implemented over a `StorageProvider`; on an appliance without one: `unavailable` |
| `storage.archive`, `storage.remove` | MANAGEMENT only, idle only, `domain` revision required, confirmation bound to session, epoch, operation, exact payload and revision; `review_id` revalidated; unbacked created content needs `acknowledge: true` and a second, different confirmation | **no capability**: `CAPABILITY_UNAVAILABLE`; a test executor simulates the contract |

New stable codes: `REVIEW_STALE`, `SELECTION_INVALID`, `BACKUP_ACKNOWLEDGEMENT_REQUIRED` (existing `ASSET_REFERENCED`, `NOT_IDLE`, `STORAGE_ADMISSION_REFUSED`, `CONFIRMATION_REQUIRED`, `REVISION_CONFLICT` are reused). An unavailable management display never blocks automatic housekeeping, and storage pressure never interrupts or blocks an existing cue.

## Publication contract for V4.2 (not implemented)

Immutable build manifests; verified asset dependency closure; active and previous build protection; explicit idle-only activation; rollback; recovery; independence from creative components. **Pinned normalisation gain:** each manifest records, per asset, the content identity, the exact approved playback gain, and the measurement and policy provenance (tool, measured loudness and true peak, target and ceiling then in force). The published gain is the build's own fact; a later configuration change never alters an existing build, only re-publication does, and `cue/normalization.py` remains the only implementation. Persistent prepared-show activation stays off until every ADR 0020 precondition holds. No composite scheduling in V4.

## Sequencing

| Increment | Content | Status |
|---|---|---|
| V4.1 | this document, ADR acceptance, shared accounting, health, logical contracts, I15 and I17, Proposed technology ADRs | software complete in review |
| V4.2 | after ADR 0036 is accepted: durable assets and metadata, immutable publication, activation, rollback, recovery, persistent protection and references, pinned gains, migration compatibility | not started |
| V4.3 | after ADR 0037 is accepted: export and backup, verification and receipts, restore, archival and reclamation, post-backup workflow, full capability integration, round-trip tests | not started |

Physical qualification (A21, A22, A42, A46, ZenPad display) is NOT RUN and separate.
