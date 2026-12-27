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
| **A. Directory and pointer (extend ADR 0006)** | content-addressed immutable object files, one immutable JSON manifest per build, one atomically replaced pointer naming active and previous; references derived from manifests | **recommended and accepted (ADR 0036, Accepted 2026-12-26 after correction)** |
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

## V4.2 follow-up (real-code repeat)

The prerequisites named in ADR 0036 are now exercised against production code, not prototypes: `tests/test_store_recovery.py` kills a real forked child process at every named boundary of `commit_library`, `publish_build`, `activate`, `rollback` and initialisation, injects ENOSPC at every physical write, and checks corruption of objects, manifests, selection and catalog, failed cleanup and bounded residue; `tests/test_store_retention.py` repeats the derived-reference and collection tests including unknown references and concurrency. The prototypes remain evidence only. Power loss and ENOSPC on the OptiPlex SSD (A21, A22) are still NOT RUN: a killed process leaves what a killed process leaves, not what a power cut can lose from the page cache.

## Correction after independent review (finding F04, 2026-12-26)

**Defect in the first model.** The first prototype (`FileStore`) and the first version of ADR 0036 derived retention only from the active and previous build pointers and treated "named by the pointer" as "visible". Run against a library, that model reclaims every retained song, take and editable source that is not in one of the two selected builds: `FileStore.collect_garbage` deletes any object the pointer does not name. It is kept in `tests/prototypes/i15_persistence.py` as the evidence for crash safety and cost only; **it is not a retention model.**

**Corrected prototype** (`tests/prototypes/i15_library.py`, `tests/test_i15_library.py`, 18 tests, clean under `-W error::ResourceWarning`): retained library catalog, immutable published revisions, a separate selection pointer and pending intents, with derived references over every root and a collector that aborts when any root is unreadable. Demonstrated: publishing does not activate; an inactive published revision stays available after later publications; changing the active build reclaims no unrelated retained song; a retained song outside every setlist and revision is protected; editable material survives selection changes; a shared asset stays while any retained entity names it; captures and pins are roots; pending transactions protect their objects until recovery abandons them; interrupted publication, activation and retention commits recover a valid committed state (injected at four boundaries); a damaged, unknown-format or dangling root makes collection remove nothing; a release that does not understand newer metadata neither deletes nor rewrites it; restoring an earlier build is a selection change.

**What the prototype does not prove.** No fsync of directories, no durability under power loss (A21, A22 NOT RUN), no ENOSPC matrix for the library files (the first prototype's ENOSPC evidence applies to the object and manifest writes only), no concurrency between writers, no cost at library scale beyond the first prototype's 10,000-asset measurement, no schema or migration from the USB cache, no retention roots for entity types that do not exist yet (they are represented only by `captures` and `pins`), and nothing about the real code. Crash points are in-process exceptions, not killed processes, for the library prototype. The recommendation stands: filesystem and atomic pointers, no database; SQLite remains a measured fallback without a demonstrated need.

