# I15 evidence note: transaction and persistence mechanism (software)

Investigation I15, **software part**, run 2026-12-26 for milestone V4.1 (ADR 0020). Class: software. Environment: Debian 13 devcontainer, aarch64, Python 3.13.5 and its standard-library `sqlite3` (SQLite 3.46.1), overlay filesystem, unprivileged user. Nothing was installed. Prototypes: `tests/prototypes/i15_persistence.py`; reproducible assertions: `tests/test_investigations_v4.py`; measurements: `python3 -m tests.prototypes.i15_persistence`. The recommendation is the **Proposed** [ADR 0036](adr/0036-durable-asset-and-metadata-persistence.md); no technology, format or migration was adopted and no runtime code uses a prototype.

**Not covered, still NOT RUN:** power-loss and ENOSPC behaviour on the OptiPlex SSD (A21, A22). A child process killed with `os._exit` leaves what a killed process leaves (written and fsynced files, a hot journal), but a real power cut can also lose data that was only in the page cache, and the devcontainer filesystem says nothing about the SSD's fsync cost or ordering.

## Question

Which storage and transaction mechanism gives atomic publication, recovery and bounded metadata with minimal dependency, and extends the existing USB-cache transaction (ADR 0006) rather than replacing it?

## Review of the repository first

`cue/cache.py` already provides: stage under `staging/<tx>/`, verify, publish to `generations/<fingerprint>/`, commit by atomically replacing `state.json` (write, fsync, rename, fsync directory), one previous generation, reconcile on open (staging and obsolete generations reclaimed), an `flock`, and a marker file that refuses to adopt a foreign directory. Fault injection hooks name nine boundaries and are covered by `tests/test_cache.py`. Content identity is SHA-256 (`cue/domain/model.py` `ContentDigest`; the importer's fingerprint). The cache and its keys stay exactly as they are.

## Candidates

| Candidate | What it is | Verdict |
|---|---|---|
| **A. Directory and pointer (extend ADR 0006)** | content-addressed immutable object files, one immutable JSON manifest per build, one atomically replaced pointer naming active and previous; references derived from manifests | **recommended (ADR 0036, Proposed)** |
| B. SQLite (stdlib) for metadata, audio stays in files | one transaction publishes a build; `user_version` for the schema | measured equal on correctness; not selected: no demonstrated benefit, extra side files and a binary format |
| C. Stored reference counters | counters updated beside the data | rejected: drift after a crash between write and counter |
| D. Embedded key-value library | new runtime dependency | rejected (AGENTS.md), no benefit shown |

## Evidence

All faults are deterministic and named; the process under test is a real child process that dies at the boundary (`os._exit(9)`: no handler, no flush, no close).

| Test | Candidate A (files) | Candidate B (SQLite) |
|---|---|---|
| Publish build `b2` over a valid `b1`; child dies at each boundary | 7 boundaries (asset and manifest and pointer, each written and renamed; directory synced): `b1` stays active until the pointer rename, `b2` after it; **never a partial or neither**; recovery finds no problem | 4 boundaries (asset renamed, rows written, before commit, after commit): `b1` until the commit, `b2` after; `PRAGMA integrity_check` is `ok` for the next opener |
| ENOSPC injected at the first write of the asset, the manifest and the pointer | `ENOSPC`, `b1` still active, recovery clean | a database limited with `max_page_count`: "database or disk is full", the transaction is rolled back, `b1` still active |
| Corrupted asset byte | recovery reports `active:<label>:digest` | not applicable (assets are files in both designs) |
| Recovery run twice | identical result, staging dropped, committed builds untouched | journal recovery happens once at open |
| Shared asset in three builds, active and previous retained | derived count 2, garbage collection removes only the one asset no retained build names | needs `build_asset` rows kept in step (queries are easy; consistency is the transaction's job) |
| Published manifest after a later, different gain policy | byte-identical (pinned gains are data in the immutable manifest) | same, if the manifest text is stored immutably |

Scale (10,000 tiny assets in one build, a deliberately harsh metadata case; real shows hold tens or hundreds of large assets), measured once on the devcontainer filesystem:

| Measure | A (files) | B (SQLite) |
|---|---|---|
| Publish | 4.05 s with 20,004 fsyncs; **2.47 s** and 10,005 with one directory sync per batch | 2.61 s |
| Open and verify the pointer's builds | 0.04 s | 0.005 s (`integrity_check`) |
| Derive references | 0.002 s | 0.005 s |
| Metadata size | 0.8 MB manifest | 3.3 MB database |

The wall times are filesystem-specific and are not a performance claim about the OptiPlex.

## Findings by topic

- **Atomic publication, crash recovery:** both designs are atomic at one point (the pointer rename, the commit); A makes the point visible and testable with one fault per file operation.
- **fsync and durability:** A needs file fsync plus directory fsync; batching directory syncs halves the count at no correctness cost in the prototype (the build is invisible until the pointer is durable). B delegates to SQLite's `synchronous=FULL`.
- **Asset identity and integrity:** content digest as the file name (both designs); recovery re-verifies digests of the retained builds.
- **Reference accounting:** derive it. A counter is the only candidate that can be wrong after a crash.
- **Immutable revisions, active and previous protection, rollback:** a manifest is written once; rollback is swapping the pointer's two names; both builds' assets are retained by the derivation.
- **ENOSPC:** A fails before the pointer moves; admission (this PR's ledger, `recheck`) refuses earlier so ENOSPC stays the exception.
- **Schema evolution:** A carries an integer `format` in every file; B uses `user_version`. Either way a newer format is refused and older ones are read.
- **Migration from the USB cache:** the cache is untouched; the new store is created beside it and a marker makes creation idempotent; rollback removes the new directory. There is nothing to migrate in V4.2 because no durable creative data exists yet.
- **Bounded metadata growth:** one manifest per retained build (active and previous), bounded receipts (ADR 0031), one small record per archived song; superseded manifests are removed with their builds.
- **Compatibility with the recovery baseline** (`docs/RELEASE-AND-RECOVERY.md`): a directory of files is copyable with ordinary tools; a SQLite database in use has a journal or WAL beside it and needs `.backup` or quiescing.

## Recommendation

Candidate A, as in ADR 0036. SQLite stays a documented fallback (same assertions already pass); it is not adopted because nothing measured shows it fixes a problem A has. The owner decides; nothing here is accepted.

## Limits of this evidence

Single-process, devcontainer filesystem, aarch64, no concurrent writers (the cache's `flock` model is assumed), no power-cut simulation, no USB media. The prototype is not production code: no locking, no garbage-collection ordering against a concurrent publish, no real schema.
