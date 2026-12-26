# ADR 0036: Persist assets and metadata as content-addressed files, immutable manifests and an atomic pointer

Status: Proposed (V4.1 recommendation from investigation I15, software part; owner approval required). Nothing of this ADR is implemented in the runtime; only isolated prototypes exist (`tests/prototypes/i15_persistence.py`). Accepting [ADR 0020](0020-storage-policy-and-transactional-publication.md) (2026-12-26) did **not** accept this technology.

Proposal reference: P08, P11 (spec §11.3). Specification: [creative-performance-appliance](../specs/creative-performance-appliance.md). Register: [V2-DECISIONS](../V2-DECISIONS.md). Evidence: [INVESTIGATIONS-I15](../INVESTIGATIONS-I15.md).

Depends on: ADR 0020

## Decision scope

Technology: the durable form of published builds, asset identity, reference accounting, receipts and the active/previous pointer, and how schema versions and migration from the existing USB cache work. The contract (what must be protected, admitted and recoverable) is ADR 0020 and is not reopened here. Production implementation (V4.2) waits for owner acceptance of this ADR.

## Context

ADR 0006 already provides a proven transaction for the USB cache: stage, verify, atomically replace one `state.json`, keep one previous generation, reconcile on open. V4.2 needs the same guarantees for immutable published builds, content-addressed assets shared between builds, pinned normalisation gains, backup receipts and a bounded amount of metadata, on a headless appliance with no runtime dependency beyond the Python standard library, and compatible with the recovery baseline (a copy of files).

## Proposal

Extend the existing mechanism; add no database and no dependency.

- **Assets** are immutable files named by their SHA-256 content digest (`objects/<digest>`), written to a staging name, fsynced, renamed and the directory fsynced. The same bytes are stored once however many builds name them.
- **A build** is one immutable JSON manifest (`builds/<id>.json`) naming its assets by digest, the cue and layer structure, and the pinned playback gain with its measurement and policy provenance per asset (ADR 0020, ADR 0022). It is written once and never modified.
- **Activation** is one atomically replaced `pointer.json` naming the active and the previous build, using the ADR 0006 sequence (write temporary file, fsync, rename, fsync directory). A build is visible only when the pointer names it.
- **Reference accounting is derived, never stored.** Which assets are retained is computed from the manifests the pointer names (and pinned or in-use records), so there is no counter that can drift after a crash. Garbage collection removes unreferenced objects and staging only after the pointer is durable.
- **Recovery** on open is idempotent: drop staging, verify the pointer's builds and their asset digests, report problems, never modify a committed build. A failed or interrupted publish leaves the old build active.
- **Versioning:** every file carries an integer `format`; a newer one is refused with an "update Cue" message, an older one is read by this release (the same rule as ADR 0031).
- **Receipts and tombstones** are small files by the same pattern: the latest verified receipt per revision and profile and the five most recent failed attempts (ADR 0031), one small record per archived song, with a bounded compaction rule.
- **Migration from the USB cache:** the cache (`generations/`, `state.json`, `measurements/`) is left exactly as it is and stays the USB-cache category. V4.2 creates the new store beside it, never rewrites or deletes cache files, and is idempotent (a marker file records the format); rollback is "remove the new directory"; cache behaviour and the `cache.*` keys do not change.
- Batching: fsync every file, but synchronise a directory once per batch rather than once per file where the measurements show a benefit.

## Acceptance gates

- **Contract gate (no hardware):** none (technology ADR; the contract is ADR 0020).
- **Technology gate:** owner acceptance of this recommendation; fault-injection and stress evidence at the V4.2 implementation (A21, A22) on simulated storage.
- **Qualification (separate, never a contract gate):** power-loss and ENOSPC behaviour on the OptiPlex SSD (A21, A22), NOT RUN.

## Alternatives

- **SQLite (standard library) for metadata, assets still in files.** Measured equal on every correctness boundary tested (a killed child process at four boundaries left an `ok` integrity check and a whole old or new build; a full database failed the transaction and kept the old state), with comparable speed. It brings no correctness advantage that the file design lacks once references are derived, and adds a journal or WAL side-file to a recovery baseline that is a file copy, a binary format and a schema-migration mechanism to maintain. Not selected; kept as a fallback if a concrete need for queries over very many entities appears (the prototype gives no such evidence at 10,000 assets).
- **Stored reference counters.** Rejected: a crash between an asset write and a counter update leaves a drifting count; derivation from manifests cannot drift.
- **Mutable manifest or in-place update of the active build.** Rejected: breaks immutability and the rollback guarantee.
- **A key-value or embedded database library.** Rejected: a new runtime dependency with no demonstrated benefit (AGENTS.md: no new runtime dependency without an ADR).

## Consequences

Simple, inspectable, rsync- and tar-able persistence that the recovery baseline already understands. Per-entity queries are linear scans of small manifests (measured in milliseconds at 10,000 assets); this is acceptable while the entity count stays in the thousands. The design requires discipline on directory synchronisation and on garbage-collection order, tested by deterministic fault injection in V4.2.

## Validation

Deterministic fault injection at each publication boundary (child process death and injected ENOSPC), a corruption test, idempotent recovery, derived-reference and garbage-collection tests, immutability of a published manifest across a policy change, and format-version tests (`tests/test_investigations_v4.py` for the prototype; the V4.2 implementation repeats them against the real code). Physical power-loss is separate evidence (A21).

## Explicitly not decided

Directory layout names, the exact JSON schema, the receipt retention numbers beyond ADR 0031, the compaction rule, the fsync batching policy, and any numeric category budget.
