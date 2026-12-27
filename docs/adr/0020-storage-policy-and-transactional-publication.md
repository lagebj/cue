# ADR 0020: Admit, retain and publish all appliance data under one storage policy that includes the USB cache

Status: Accepted (owner, 2026-12-26, milestone V4 prompt). Contract only. The first software increment (V4.1: accounting, admission, health and the logical management contracts) is implemented; durable persistence, immutable publication, activation, rollback and recovery are not (V4.2), and the metadata technology is NOT accepted (ADR 0036 is Proposed).

Proposal reference: P08, P11 (spec §11). Specification: [creative-performance-appliance](../specs/creative-performance-appliance.md). Register: [V2-DECISIONS](../V2-DECISIONS.md).

Depends on: ADR 0017

## Acceptance history

- **2026-12-26, owner (V4 milestone prompt):** accepted as a contract, subject to the refinements below. Acceptance is **not** acceptance of a database or metadata persistence technology, a serialization or archive format, a new runtime dependency, a migration mechanism, hardware qualification or production deployment; it does **not** approve the previously proposed numerical category budgets (only the existing accepted V1 cache limits of ADR 0007 and the display thresholds below are numbers in force); and it accepts no other Proposed ADR. Power-loss and ENOSPC behaviour on the OptiPlex (A21, A22) stay NOT RUN.

## Refinement of 2026-12-26 (owner, V4): technical housekeeping versus musical retention

Storage management distinguishes two things and never confuses them.

- **A. Technical housekeeping, owned by the appliance and automatic:** abandoned transaction staging, incomplete writes, temporary files, obsolete cache generations under the ADR 0007 contract, bounded logs and diagnostics, explicitly disposable analysis artifacts, and explicitly disposable render candidates and abandoned working material.
- **B. Musical content retention, owned by the operator and never automatic:** retained songs, generated cues, retained captures and takes, editable arrangements, approved creative material, archived songs and setlists, instrument installations, synthesis assets and (later) AI models. **A retained song or creative session is never silently deleted merely because it has not been used recently**; no musical retention heuristic (age, recency, "least recently used") may remove it.
- When storage cannot safely take new work, the appliance **refuses the new work**, protects the existing performance material and explains how space can be reclaimed. The operator never needs SSH, a shell or manual directory cleanup.
- Where this ADR's earlier text allowed automatic reclaim of "old drafts" or of "imported songs that no setlist references", that allowance is **narrowed**: only material explicitly marked disposable (candidates, abandoned working material) is reclaimed automatically; an **explicitly retained** imported song is operator-managed and is listed as reclaimable for the operator to archive, never removed by the appliance on its own (the distinction between that and the transient USB cache is the owner decision of 2026-12-26 recorded below). The spec's 14-day and LRU wording (§11.1, §11.2) is reconciled the same way (spec §11.5.1).

## Refinement of 2026-12-26 (owner, V4): accounting, indicator and admission

- **One authority.** The USB cache is a category of the shared policy: `cache.min_free_bytes` is the global reserve, `cache.max_total_bytes` the cache category ceiling and `cache.max_setlist_bytes` its per-item limit; the keys and behaviour are unchanged and the cache's limit rule and the shared policy are the **same function** (`cue/storage/policy.py: limit_shortfalls`). Categories have ceilings (limits, never allocations; none is approved except the cache's), a global reserve, reservations for pending work and peak write-footprint accounting that includes staging and temporary bytes; a shared asset is stored and counted once, and reclaimable bytes are physical bytes actually freed.
- **A failed, missing or stale measurement is never permission to write.** New work is refused with stable machine-readable reasons; existing playback is never blocked by storage pressure.
- **Display thresholds (owner-approved):** below 85 % used NORMAL, from 85 % LOW, from 95 % CRITICAL, computed from the measured filesystem capacity (never the nominal 128 GB); the protected reserve is authoritative, so reaching it is CRITICAL and write-restricted at once. Unavailable or stale information is UNKNOWN, never a healthy state. A read-only indicator exists in every mode and never blocks, interrupts or deletes (spec §11.5.2).
- **Operator-facing entities, not paths** (spec §11.5.3), and the **post-backup review** (spec §11.5.4, ADR 0031) are logical contracts; the appliance, not the management device, decides every protection and eligibility.

## Owner decisions of 2026-12-26 (independent review of PR 27)

- **Imported material, two different things.** (A) *Transient imported USB cache content* (the ADR 0006/0007 generations) stays appliance-managed: the existing automatic cache retention and cleanup, the existing cache limits and the active/previous generation protection are unchanged. (B) *Imported songs explicitly retained in the musical library* are operator-managed musical content: they are never deleted automatically because they are unused, old, unreferenced by a setlist or recoverable from an earlier USB stick; they leave the device only through explicit, operator-approved storage management under the applicable protection and confirmation rules. An ordinary USB import is **not** an instruction to retain a permanent library copy; retaining is a separate, explicit act.
- **The 85 % and 95 % thresholds communicate storage health. They are not independent write-admission thresholds.** Admission is decided only by the global minimum free-space reserve, the category ceilings, pending reservations and what the operation actually needs. Write admission may therefore be restricted below 85 % or 95 % (for example by a large request against the reserve), and CRITICAL utilisation does not by itself prohibit an otherwise safely admitted operation. Reaching or threatening the protected reserve restricts unsafe writes at once; existing playback is never affected.
- **Accounting contract (review finding F02).** A filesystem reading is a snapshot, not the truth about finished work: it reflects a commit only if it began after it. The ledger keeps every committed write, and every residue a failed operation leaves behind, as *unobserved consumption* until both a filesystem reading and a usage scan that began after it exist, so capacity consumed by a finished operation never reappears merely because the pending table forgot it, and is never counted twice once a later reading includes it. A delayed collector result never overwrites a newer one. A commit may not exceed its reservation (growth needs a successful expansion); the *peak* footprint, including staging charged to its own category where named, counts against category ceilings; a failure releases only the bytes actually reclaimed; a missing or failed reading fails closed. Health, `available_bytes` and admission use the same view. No userspace check can exclude an unrelated writer between check and write: writers must `recheck` at write boundaries and treat ENOSPC as a normal failure.
- **Confirmation (review finding F01).** The appliance owns the doubled-confirmation sequence for removal of created or approved content that no verified backup of its current revision covers; a caller-supplied flag is never evidence. See ADR 0031 and spec §11.5.4.
- **Retention roots (review finding F04).** Retention is derived from the complete set of roots (retained library entities, published revisions, active and previous selections, pins, pending transactions), not from the active and previous build pointers alone; see ADR 0036 (Proposed).

## Publication contract prepared for V4.2 (not implemented)

Immutable build manifests; a verified asset dependency closure; active and previous build protection; explicit idle-only activation; rollback; recovery; and published builds independent of creative components. **Pinned normalisation gains (ADR 0022):** a published build's manifest records, per asset, the identity of the audio (content digest), the **exact approved playback gain**, and the measurement and policy provenance that produced it (tool and version, measured loudness and true peak, target and ceiling in force). The published gain is the build's own fact: a later change of the normalisation configuration never modifies an existing build, and re-publication is the only way to change it. There is one normalisation implementation (`cue/normalization.py`); publication copies its result and never recomputes it. Persistent prepared-show activation stays disabled until every precondition in the list below is satisfied; composite scheduling is not part of V4.

## Decision scope

Contract: shared admission, protection, transactional publication, activation preconditions and rollback. The metadata store technology and migration mechanism are not decided here (proposed separately in [ADR 0036](0036-durable-asset-and-metadata-persistence.md), Proposed).

## Context

ADR 0006/0007 bound and protect the USB cache only. V2 adds captures, drafts, renders, published builds, models and logs on a 128 GB SSD. Conflict C07.

## Proposal

- One shared admission policy: the existing USB cache (ADR 0007: 20 GiB total, 8 GiB per setlist, 15 GiB reserve, one previous generation) is a category of it, not a separate budget; existing `cache.*` keys keep their meaning. New categories (creative working set, durable published audio, models, logs) have ceilings; the global free-space reserve takes precedence; bytes shared by reference are counted once; admission accounts for staging and concurrent reservations.
- Protected classes (active and previous published builds, pinned, approved, playing, pending transaction) are never evicted; when nothing safe remains new work is refused, never the show. Routine manual cleanup is not an operational requirement.
- **Songs and setlists (ADR 0017).** Bytes shared by songs and setlists are stored and counted once, with reference counts. **Deleting a setlist** is allowed unless it is the active or the retained previous one, and it leaves its songs in the library. **Deleting a song** is blocked while any setlist references it; the controller lists those setlists, and the operator removes the song from them and then deletes it in two deliberate steps. Every deletion shows its consequences first. **Automatic reclaim** is limited to disposable data: abandoned staging and explicitly disposable candidates and working material (narrowed by the 2026-12-26 refinement: an imported song is retained material and is never reclaimed automatically). Songs with created or approved content, pinned songs and anything in an active or previous setlist are never reclaimed without the operator; when space runs out the appliance refuses new work and never removes songs. Unreferenced, unprotected songs are listed as reclaimable so storage can be managed from MANAGEMENT.
- Publication is transactional (stage, verify digests, atomically switch the active pointer, keep the previous build, recover after power loss), following ADR 0006. Imported audio needed by a build is owned by the build.
- **Persistent prepared-show activation is permitted only when all of these hold:** complete dependency closure; asset integrity; immutable publication; protection of active and previous builds; transactional activation; safe rollback; bounded storage; recovery after interruption or power loss.
- **Sampled instruments, synthesis assets and AI models are three separate categories (refinement of 2026-12-25; supersedes the specification's former shared 8 GiB "models and instruments" allowance).** Factory instruments (ADR 0033) have an initial library target of 5 to 8 GiB and an initial configurable ceiling of 10 GiB; AI models keep a separately configurable budget. Neither raises the global reserve or weakens the minimum free-space protections, and the sum of all ceilings plus the reserve must be reconciled with the physical SSD (spec §11.1). Admission of an instrument installation counts its peak footprint (archive, extraction, temporary downloads, scratch and concurrent reservations). Installed factory instruments are persistent managed assets: ordinary cache eviction and creative cleanup never remove them; removal is explicit and lists the editing it would end. Approved and published audio never depends on them.
- **Synthesis engines, presets and wavetables (ADR 0033, 2026-12-25)** are the second of those categories, a managed factory category with an initial budget of about 1 GiB, the same protection as instruments and no runtime download; the summed ceilings plus the reserve are reconciled in spec §11.1.
- **Creative session material (ADR 0024, 2026-12-25)** (source captures, alternative takes, analysis results, pending job reservations, rendered candidates, retained stems and staging) is accounted within the existing creative working and durable categories under their protection classes, bounded by configurable limits on capture duration, captures per session, total session storage, pending jobs, job duration and retained alternatives, and reserved at admission together with queued jobs; disposable captures and abandoned candidates fall under the bounded retention policy, explicitly retained and referenced material keeps its protection, and a failed or interrupted capture or job never exposes an incomplete asset as valid.
- **Independently retained layer stems (ADR 0024)** are ordinary creative assets within the existing categories: working drafts in the creative working set, approved, pinned and published stems in the durable category, bytes shared between revisions and candidates counted once by content, and protection classes unchanged. Obsolete, disposable and unreferenced candidates stay under bounded automatic retention.
- Simulated composite playback may use immutable fixtures before this subsystem exists. Pinned gains (ADR 0022) integrate with the manifest once publication exists.

## Acceptance gates

- **Contract gate (no hardware):** Owner decision on categories and protection (**accepted 2026-12-26**); I15 (software) on the transaction mechanism (**software part complete 2026-12-26**, [INVESTIGATIONS-I15](../INVESTIGATIONS-I15.md); recommendation in ADR 0036, Proposed).
- **Technology gate:** Metadata store and migration mechanism after I15: **open** until the owner accepts ADR 0036.
- **Qualification (separate, never a contract gate):** Power-loss and ENOSPC behaviour on the OptiPlex SSD (A21, A22).

## Alternatives

- Per-feature private quotas (rejected: double counting, no global reserve)
- Manual cleanup by the operator (rejected: spec §11.1)

## Consequences

The existing cache keys and semantics stay valid; migration must be idempotent and rollback compatible.

## Validation

Fault injection at each boundary (A21), stress (A22), A06, A20, A23, all with simulated storage.

## Explicitly not decided

Storage technology, exact byte values (spec values are proposals; verify against the real SSD).

## Implementation record (V4.2, in review)

Implemented as software in `cue/store/` (see [STORAGE](../STORAGE.md) "Durable store"): immutable build manifests with a verified asset dependency closure and pinned gains with provenance; protection of the active and previous builds and of every other retention root; explicit idle-only transactional activation; rollback; recovery after interruption; bounded storage through the one shared ledger. Persistent prepared-show **playback** is not enabled: the store reports whether the existing engine can play a build and refuses the plan otherwise; composite scheduling is V5 and physical qualification (A21, A22) is NOT RUN. The PR 27 recheck gap (an admitted writer continuing while category accounting was unresolved) is closed (`tests/test_storage_recheck_unresolved.py`). Export, restore and operator-authorised archival are V4.3. PR 28 remediation: admission is for the peak footprint (staging, replacement and metadata counted, deduplication either avoids the write or is charged), rechecks are never clamped into the reservation and run immediately before the final metadata write, ledger settlement is inspected, a commit whose durability is unconfirmed keeps the whole footprint accounted until reconciled, and activation preconditions are re-verified by an explicit per-session preparation rather than assumed from history. Second remediation: a repair is admitted by the allocation the filesystem will actually grow (measured, charged to the object's recorded category, staging judged separately), and a selection whose durability is unconfirmed is not performance-ready until reconciled. Final remediation: category admission follows content identity discovered during ingestion, before publication; an integrity observation withdraws the preparation of every dependent build regardless of the discovering operation.

### Addendum (PR 28 closure review, implementation only)

Format 1 and the accepted intent are unchanged. Every reservation an operation acquires, including those added or expanded while writing, is settled on every outcome; a retained object repaired by a failed transaction stays protected and is accounted under its recorded category. See [STORAGE](../STORAGE.md) "PR 28 closure".
