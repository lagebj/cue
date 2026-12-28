# ADR 0036: Persist assets and metadata as content-addressed files, immutable manifests and an atomic pointer

Status: Accepted (owner, 2026-12-26, after the independent review of the corrected contract, PR 27). Accepted: content-addressed immutable asset files; JSON manifests; atomic filesystem metadata transactions; derived reference accounting; separate retained library and active/previous performance selection; immutable published revisions independent of activation; complete retention-root accounting; conservative garbage collection; explicit operator-authorised removal of meaningful musical content; non-destructive software rollback; preservation of committed V2 data when returning to an earlier release; no database or additional runtime dependency without a demonstrated need. **Not accepted by this decision:** the exact persistence schema (layout names, JSON fields, migration steps remain a V4.2 decision), production implementation of durable persistence, completion of V4.2, physical SSD or power-loss qualification (A21, A22 NOT RUN) and deployment. Nothing of this ADR is implemented in the runtime; only isolated prototypes exist (`tests/prototypes/i15_persistence.py`, `tests/prototypes/i15_library.py`). History: first proposed and corrected on 2026-12-26 after review finding F04.

Proposal reference: P08, P11 (spec §11.3). Specification: [creative-performance-appliance](../specs/creative-performance-appliance.md). Register: [V2-DECISIONS](../V2-DECISIONS.md). Evidence: [INVESTIGATIONS-I15](../INVESTIGATIONS-I15.md).

Depends on: ADR 0020

## Decision scope

Technology: the durable form of published builds, asset identity, reference accounting, receipts and the active/previous pointer, and how schema versions and migration from the existing USB cache work. The contract (what must be protected, admitted and recoverable) is ADR 0020 and is not reopened here. Production implementation (V4.2) waits for owner acceptance of this ADR.

## Context

ADR 0006 already provides a proven transaction for the USB cache: stage, verify, atomically replace one `state.json`, keep one previous generation, reconcile on open. V4.2 needs the same guarantees for immutable published builds, content-addressed assets shared between builds, pinned normalisation gains, backup receipts and a bounded amount of metadata, on a headless appliance with no runtime dependency beyond the Python standard library, and compatible with the recovery baseline (a copy of files).

## Proposal (corrected 2026-12-26 after independent review finding F04)

Extend the existing mechanism; add no database and no dependency. The first version of this ADR described retention only in terms of the active and previous build pointers and said a build is visible only when the pointer names it. That conflated three different things and could not represent the musical library. The corrected model separates five.

| Concern | What it is | Authority / form |
|---|---|---|
| **A. Retained library state** | Committed musical entities and their relationships: songs, setlists, revisions, retained creative material (captures, takes, editable arrangements, layer stems), pins | one atomically replaced catalog (`library.json`), commit = one rename |
| **B. Published immutable revisions** | Validated arrangements or builds, independent of whether they are selected for performance | `revisions/<id>.json`, written once, never modified; visible once the catalog names it |
| **C. Active selection** | The build currently prepared for performance | `selection.json` |
| **D. Previous selection** | The retained rollback build | `selection.json` (same atomic file) |
| **E. Pending transactions** | What an admitted operation needs until it completes or is abandoned | `pending/<txn>.json` intents |

- **Assets** are immutable files named by SHA-256 (`objects/<digest>`), written to staging, fsynced, renamed, directory fsynced; the same bytes are stored once however many entities name them.
- **Publication does not activate.** Publishing writes the immutable revision (naming the retained songs' digests and the pinned playback gains with provenance, ADR 0020/0022) and then commits the catalog; the revision is then visible, reusable, exportable and protected while inactive. **Activation** is a separate atomic replacement of `selection.json` (active, previous). Switching selection never discards retained library material.
- **Reference accounting is derived, never stored, from the complete set of retention roots:** retained songs independent of setlists; retained setlists; published inactive revisions; the active and previous builds; pinned and approved assets; retained creative sessions, captures and takes; editable arrangements and retained layer stems; pending transactions; and any other material an Accepted ADR declares retained. Future entities are represented by documented contracts or fixtures in V4.1; no creative functionality is implemented. **Absence from the active and previous pointers is not authorisation to delete.**
- **Four different operations, never conflated:** (1) *recovering abandoned transaction staging* (idempotent, on open; drops temporary files, uncommitted intents and revision files the catalog never named); (2) *automatic collection of genuinely disposable artifacts* (objects no root names; runs only after the metadata is durable); (3) *operator-authorised archival or removal of content* (an explicit, reviewed, revalidated, confirmed action under ADR 0020/0031, a catalog commit followed by collection); (4) *metadata compaction* (bounded rewrite of receipts and tombstones, never of committed revisions).
- **Collection fails conservatively.** If any root cannot be read, is a newer format, is malformed, or names something that does not exist, collection aborts with nothing removed: failing to understand a reference is never read as the absence of one.
- **Recovery:** idempotent on open; a failed or interrupted publication leaves the catalog and selection at their last committed state; an interrupted activation leaves the old or the new selection, never a blend; a crash between the catalog commit and clearing the intent is harmless.
- **Versioning:** every file carries an integer `format`; a newer one is refused with an "update Cue" message and is never rewritten or deleted; an older one is read.
- **Receipts and tombstones** are small files by the same pattern with the ADR 0031 bounds, compacted by (4).
- **Simplest correct approach.** One catalog pointer for library state plus a separate selection pointer, with immutable manifests, provides the needed guarantees on a filesystem; no database is requested by the owner and the evidence shows no concrete need for one.

### Migration and rollback (corrected)

The cache (`generations/`, `state.json`, `measurements/`) is left exactly as it is and stays the USB-cache category; the new store is created beside it, idempotently, never rewriting or deleting cache files; `cache.*` keys do not change. "Rollback" is five different things and none of them is "remove the new storage directory":

1. **Abandoning an empty, newly initialised store** that has never received committed operator material: may be removed (a store with committed musical material is never removed automatically).
2. **Rolling back the software release:** committed V2 data is preserved. An older release may not understand newer V2 metadata, but it must not delete or reinterpret it (prototype-tested: it refuses to read it and changes nothing); the existing USB-only recovery path works without destroying the store.
3. **Recovering an interrupted transaction:** the recovery above.
4. **Restoring an earlier valid performance build:** a selection change (`selection.json`), never a deletion.
5. **Explicitly discarding operator-owned musical content:** only the reviewed, confirmed operator action of ADR 0020/0031.

Forward-recovery consequence: after a rollback of the software release, V2 features are unavailable until a release that understands the format returns; the data remains intact and exportable by that release.

## Acceptance gates

- **Contract gate (no hardware):** none (technology ADR; the contract is ADR 0020).
- **Technology gate:** owner acceptance of the corrected contract (**done 2026-12-26**); fault-injection and stress evidence at the V4.2 implementation (A21, A22) on simulated storage.
- **Qualification (separate, never a contract gate):** power-loss and ENOSPC behaviour on the OptiPlex SSD (A21, A22), NOT RUN.

## Alternatives

- **SQLite (standard library) for metadata, assets still in files.** Measured equal on every correctness boundary tested (a killed child process at four boundaries left an `ok` integrity check and a whole old or new build; a full database failed the transaction and kept the old state), with comparable speed. It brings no correctness advantage that the file design lacks once references are derived, and adds a journal or WAL side-file to a recovery baseline that is a file copy, a binary format and a schema-migration mechanism to maintain. Not selected; kept as a fallback if a concrete need for queries over very many entities appears (the prototype gives no such evidence at 10,000 assets).
- **Stored reference counters.** Rejected: a crash between an asset write and a counter update leaves a drifting count; derivation from manifests cannot drift.
- **Mutable manifest or in-place update of the active build.** Rejected: breaks immutability and the rollback guarantee.
- **A key-value or embedded database library.** Rejected: a new runtime dependency with no demonstrated benefit (AGENTS.md: no new runtime dependency without an ADR).

## Consequences

Simple, inspectable, rsync- and tar-able persistence that the recovery baseline already understands. Per-entity queries are linear scans of small manifests (measured in milliseconds at 10,000 assets); this is acceptable while the entity count stays in the thousands. The design requires discipline on directory synchronisation and on garbage-collection order, tested by deterministic fault injection in V4.2.

## Prerequisites for V4.2 (none satisfied by this PR)

The independent review and owner acceptance of this ADR are done (2026-12-26). Still required: a decision on the exact catalog/revision/selection schema and its migration from format 1; a real-code repeat of the prototype tests (`tests/test_i15_library.py`) including child-process death and ENOSPC at each boundary; the retention roots of every entity type that exists by then; the ADR 0020 persistent-activation preconditions; physical power-loss and ENOSPC on the OptiPlex (A21, A22, NOT RUN).

## Validation

Deterministic fault injection at each publication boundary (child process death and injected ENOSPC), a corruption test, idempotent recovery, derived-reference and garbage-collection tests, immutability of a published manifest across a policy change, and format-version tests (`tests/test_investigations_v4.py` and `tests/test_i15_library.py` for the prototypes; the V4.2 implementation repeats them against the real code). Physical power-loss is separate evidence (A21).

## Explicitly not decided

Directory layout names, the exact JSON schema, the receipt retention numbers beyond ADR 0031, the compaction rule, the fsync batching policy, and any numeric category budget.

## Implementation record (V4.2, in review; the schema decision)

The owner authorised the detailed V4.2 persistence design within the Accepted architecture, **subject to independent review of the V4.2 PR**. Nothing in the Accepted decision above is reopened; this section records only what the first implementation fixed. **Format 1** (the exact layout, documents, identities and revision rule are in [STORAGE](../STORAGE.md) "Durable store"): `CUE-STORE` marker written last; `catalog.json` (the existing logical manifest unchanged, plus object sizes and categories, published-build records, pins and reserved extension roots); `selection.json`; `objects/<sha256>`; `builds/<uuid>.json`; `pending/<uuid>.json`; `staging/`. Identities: opaque UUIDv4 for new entities, existing valid ids preserved, SHA-256 for content only, no user text in any path. Revision: `generation + selection.seq`, one monotonic number. **Migration:** none, because no durable V2 format other than format 1 has existed in production; a newer or unknown format is refused untouched. **Prerequisites listed above:** the schema decision (this section), the real-code repeat of the prototype tests with child-process death and ENOSPC at every boundary (`tests/test_store_recovery.py`, `tests/test_store_retention.py`), the retention roots of the entity types that exist (assets, songs, drafts, setlists, builds, pins, selections, pending) plus reserved extension roots for captures, takes, arrangements and layer stems that have no behaviour yet, and the ADR 0020 preconditions as software (persistent *playback* of the selection stays disabled). Still open: OptiPlex power-loss and ENOSPC (A21, A22) and the V4.3 operations. **PR 28 remediation (independent review findings F01 to F06, same format 1, no layout change):** the commit point is the rename and confirmed durability is a separate event (an uncertain commit deletes nothing, keeps its intent, refuses writes until `reconcile()`); recovery validates every retention root before any destructive cleanup, treating unknown as not-absent; peak admission counts staging, replacement and metadata and never clamps a write into its reservation; an ordinary library edit is validated as a transition and cannot remove or rewrite retained material (explicit removal and archival remain V4.3); the management inventory uses the same retention graph as physical collection; and playback support, integrity, preparation and availability are separate facts. Owner decisions still open (reviewer recommendations only): retained-imported-audio category, controller operations for publication/activation/rollback, and a future explicit non-destructive recovery of a corrupt selection. If the independent review changes the schema before it is released, the change is made in the same format 1, because nothing has shipped. **PR 28 second remediation (same format 1, no document change):** post-commit housekeeping is structurally separated from the transaction (the pre-commit handler ends at the commit point; later phases are total and cannot undo or misreport a confirmed commit); an uncertain commit is derived from pending-intent evidence at recovery and stays unresolved across restarts until metadata synchronisation succeeds; an unexplained published manifest is retention uncertainty and protects the content it may name, in the collector and in the operator view alike; and damage to shared content invalidates every dependent build. No Proposed ADR is accepted and the detailed schema remains pending independent review and owner approval. **PR 28 final remediation (same format 1):** recovery derives uncertainty from every pending intent (catalog and selection independently); retained content is admitted in its recorded category once its identity is discovered; every integrity observation invalidates all dependent prepared builds. Accepted intent unchanged.

### Addendum (PR 28 closure review, implementation only)

Format 1 and the accepted intent are unchanged. Integrity observations made by the object layer during reuse, publication or replacement are recorded by the store against the content identity before any repair is attempted, so a failed repair cannot leave known-bad content playable. See [STORAGE](../STORAGE.md) "PR 28 closure".

### Addendum (V4.3, implementation only)

Format 1 is unchanged in its catalog, selection, build and object documents. V4.3 adds, additively: a `receipts/` directory of strict, bounded evidence documents (backup receipts, restore records, archival tombstones; history, never retention roots; a newer document is preserved and never rewritten; the directory is created when missing), the intent kinds `archive` and `export`, and an evidence sequence that joins the single domain revision. Archival is a separate transaction type, never a mode of `commit_library`.
