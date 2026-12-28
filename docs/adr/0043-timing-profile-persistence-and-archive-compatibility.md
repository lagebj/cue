# ADR 0043: Persist timing knowledge as content-addressed timing documents referenced from a format 2 catalog, and write archives at the lowest format that can express them

Status: Proposed (awaiting the owner). Recommends the concrete persistence and compatibility format that ADR 0040 and spec §11.6 require before **any** timing profile data is persisted. It accepts nothing, selects no learning algorithm, estimator or audio technology, persists nothing and changes no existing behaviour: persistence format 1 and archive format 1 remain exactly as implemented in V4.2 and V4.3, and no code reads or writes a timing document. Nothing here is an Accepted decision, a qualification or an authorisation to implement V4T; the owner decides (see "Owner decisions required").

Proposal reference: P26 (spec §11.6, §8.12). Specification: [creative-performance-appliance](../specs/creative-performance-appliance.md). Register: [V2-DECISIONS](../V2-DECISIONS.md).

Depends on: ADR 0020, ADR 0031, ADR 0036, ADR 0037, ADR 0040

Dependency classes (spec §15.4). **Normative acceptance dependencies:** the line above, all Accepted. **Coordinates with, not an acceptance dependency:** ADR 0038, 0039 and 0041 (what the timing knowledge means, which mode may write it and what layer behaviour consumes it); ADR 0042 (unrelated, stays Proposed; destructive USB formatting stays disabled). **Implementation prerequisites:** owner acceptance of this ADR and the measurement step T0 below, then sub-wave V4T. **Hardware integration prerequisites:** none for V4T. **Qualification prerequisites:** A21, A22 (power loss and ENOSPC on the OptiPlex SSD, extended to the timing commit), A46 and A117 (clean-instance restore, extended), all NOT RUN.

## Decision scope

Technology and compatibility: how timing observations, candidate profiles and approved profile revisions are represented on disk and in an archive; how a published build pins an approved revision; how persistence format 1 evolves; what an older release does with newer data; how backup coverage, retention and accounting extend; and how interrupted transactions recover. **Not decided here:** the learning, weighting or condensing algorithm; any estimator, tracker, stretcher or DSP library; the controller operations and mode transitions that reach these functions (V2T); the arrangement-level timing behaviour and fallback model (ADR 0041, V5T); passage landmarks (V7T); final numerical limits (measured in T0). This ADR extends ADR 0036 and ADR 0037 by an explicit new format number; it does not amend them (both are Accepted and keep their text) and it does not reopen ADR 0040's logical contract.

## Existing architectural context (verified in the code, not assumed)

1. **Store format 1** (`cue/store/`): `CUE-STORE` marker, `catalog.json` (the one atomic commit), `selection.json`, content-addressed `objects/<sha256>`, immutable `builds/<uuid>.json` named in the catalog with their SHA-256, `pending/<uuid>.json` intents, disposable `staging/`, and non-root evidence in `receipts/`. Every document carries an integer `format`, is strictly validated (**an unknown key is `STORE_CORRUPT`**), and a **newer `format` is `UNSUPPORTED_FORMAT`: the store is opened unavailable, nothing is read-modified, rewritten, collected or deleted** (`schema.check_format`). `schema.MIGRATIONS` is empty by design; no format other than 1 has existed.
2. **The catalog is the gate.** An older release reads the marker (layout and ownership, format 1), then the catalog. A catalog of a newer format therefore refuses the whole store before any selection, build or object is trusted. Retention roots of an unknown *kind* already produce the same refusal and "the store refuses to collect": failing to understand a reference is never read as the absence of one.
3. **Derived retention.** Roots are derived on every call from the catalog, builds and pending intents (`derive_roots`), never stored. Collection aborts if any root is unreadable. Objects carry a `category`; admission, peak accounting and the 85 % / 95 % health thresholds are shared with the USB cache (`cue/storage/`).
4. **Published builds** are immutable, pin gains and capability requirements, and are verified byte for byte (closure read and hashed) at publication, activation and rollback. `required` capabilities a release cannot play make a build **unready, never silently reinterpreted** (`domain/capabilities.py`); `reserved` metadata is small, opaque, preserved and **never interpreted** (V4.3 uses it for fixtures only).
5. **Archive format 1** (`cue/archive/`): directory, strict `manifest.json`, content-addressed chunks (assets keyed by digest), `COMPLETE` written last. A newer `format` is refused before the manifest is read further; an older one is restored (ADR 0037). The `creative` block and `capabilities.reserved` are opaque, bounded to 64 KiB and are not a schema.
6. **Backup coverage is semantic and per receipt** (`storage/inventory.coverage`, `domain/fingerprint.py`): a receipt counts only for the exact revision, the exact structural fingerprint and a closure that includes every digest of the song under the receipt's profile (roles `PLAYBACK` and `EDITABLE`). Partial receipts are never combined.
7. **Restoration** deduplicates by digest, restores conflicts as copies with remapped identities (assets, songs, cues), keeps capability metadata with its build, never activates and never starts audio.
8. **Nothing is deployed.** No runtime module opens a store (`tests/test_store_compat.py`); format 1 has no production data. This does not make a silent change to format 1 acceptable: the format number is a reviewed, tested contract, and a rule that depends on "nothing has shipped" decays silently on the day something does.

## Proposal

### 1. Entities (logical, then physical)

Five kinds of timing information (ADR 0040, spec §8.12.8), each with exactly one persistence rule:

| Kind | Persistence | Mutability | Retention |
|---|---|---|---|
| **A. Timing observation** (compact result of one explicitly initiated, explicitly stopped rehearsal run) | immutable *timing document* (below), referenced from the catalog | immutable | bounded; operator-visible working data; never auto-collected |
| **B. Candidate profile** (working knowledge derived from observations) | immutable timing document per candidate version, referenced from the catalog as the current version plus a bounded history | the *reference* advances; each version is immutable | bounded; operator-visible working data; never auto-collected |
| **C. Approved profile revision** | immutable timing document, **stable `revision_id` (UUIDv4) and verifiable content digest**; the catalog record is append-only | immutable; only a `state` flag (`approved` to `retired`) changes, in the catalog record, never in the document | retention root while referenced; protected; removal only by explicit operator action |
| **D. Published performance dependency** | a `timing` block in the published build document: `{song_id, revision_id, digest}` per pinned revision; the document's digest is also in the build's retention digests | immutable with the build | as the build |
| **E. Volatile live timing state** | **never persisted** | volatile | none |

**E is never persisted by anything.** Not the current tempo estimate, beat phase, tracking confidence, current timing correction, a candidate temporarily selected for rehearsal evaluation, a cancelled or crashed run, or any partial result. A run writes **nothing** while it is running; it produces exactly one transaction at the operator's stop (the whole compact observation) or none (cancel, crash, power loss). No timing state is carried through `selection.json`, the read-only status publication, diagnostics or logs, and a restart begins empty and silent (ADR 0016). A retained tempo prior carries tempo only; **the document schema has no field that can hold a beat phase or an anchor position**, so a stored prior cannot establish phase (spec §7.5.5a).

### 2. Timing documents: the physical representation

A **timing document** is a canonical JSON object stored as an ordinary content-addressed object (`objects/<sha256>`, category `timing`). This reuses, without a new mechanism: streaming staged write, hash while writing, fsync, rename, mode 0444, hash-verified reuse, integrity observation, derived reference accounting, conservative collection, shared admission and category accounting, and (in the archive) the existing digest-keyed chunk store and read-back verification.

- **Canonical serialisation.** UTF-8, sorted keys, no insignificant whitespace, ASCII-escaped, **integers only** (no floating point, no NaN): tempo in milli-beats-per-minute, durations in microseconds, confidence and proportions in parts per thousand, counts as integers. Integer-only content hashes identically on any platform and in any reader language (the ZenPad, an auditor). The digest is SHA-256 of exactly those bytes, so identity is verifiable without trusting the writer.
- **Store-independent and identity-free.** A timing document contains **no `store_id`, no song id, no cue id, no asset id and no local path**. It therefore has the same digest on every appliance, so an approved revision restored into a clean instance is **byte-identical** and its pin still resolves. The association to a song, and of a passage to a cue, lives in the catalog record (below) and is remapped by restore exactly as asset, song and cue identities already are.
- **Envelope (all documents):** `schema` (integer; **the minimum reader version that can interpret it**), `kind` (`timing-observation`, `timing-candidate`, `timing-profile`), and the kind's body. Strict validation: unknown key, unknown enum value, out-of-range integer, over-bound list or document, or a `schema` newer than the reader is a **refusal of that document** (a stable code; the object is retained untouched), never a best-effort reading.
- **Body (logical fields; exact bounds are provisional and fixed in T0):**
  - *Passage* (shared by all three kinds): `key` (document-local `p1`, `p2`, …, never a cue id), `opening` (`tempo_mbpm` or null, `pulse_confidence_ppt`), `tempo` (`min_mbpm`, `median_mbpm`, `max_mbpm`), `variation_ppt`, `subdivision` (`pulses_per_beat`, `confidence_ppt`), `transitions` (to `key`, `kind` from a small closed set including `unknown`, `confidence_ppt`), `confidence_ppt`, `quality` (`beats_observed`, `dropouts`, `usable_ppt`), `uncertainty` (closed list of codes such as `insufficient_evidence`, `contradictory`, `unsupported_situation`). A song-level entry is a passage with key `p0`; song-level and passage-level timing are therefore separate, and **no song has one fixed BPM**: a tempo is always a range with a median and a variation.
  - *Observation*: `run` (`run_id` UUIDv4, `duration_ms`, `ended` with `clock` of `reliable`, `unreliable` or `unavailable` and a UTC date or null, the archive's own convention, informational only), `source` (`reference_only` or `reference_with_playback`, and the declared reference capability *class name*, never a device identity), `estimator` (`name`, `version`: **provenance text, not a selection**), `passages`. No raw audio, no beat positions beyond the compact summary.
  - *Candidate*: `passages`, `lineage` (`based_on` approved revision digest or null; `observation_count`, `run_span`, `quality` summary; the algorithm's `name` and `version`; an *informational* list of contributing observation digests that **need not resolve**, because observations are bounded and may be condensed).
  - *Approved profile*: `passages` and `provenance` (counts, quality, span, algorithm name and version, and informational source digests that need not resolve). An approved revision is **self-sufficient**: nothing it needs is in an observation, a candidate or a recording, so it never makes an observation a retention root and a Performance backup never needs the learning evidence.

### 3. Catalog format 2 (the only change to an existing document)

The catalog gains one required key in format 2, `timing`:

```
timing: { songs: { <song_id>: {
    observations: [ {digest, run_id, seq} ... ],                 # oldest first, bounded
    candidates:   [ {candidate_id, digest, based_on, seq} ... ],  # newest last; the last one is current; bounded history
    revisions:    [ {revision_id, index, digest, seq, state, supersedes} ... ],   # append-only, index 1.., state approved|retired
    passages:     { <key>: {cue_id | null} }                      # remapped by restore; cue_id only until V7T defines landmarks
} } }
```

- `seq` is the catalog `generation` at which the record was committed (the existing single monotonic revision; no second counter). Dates are never identities.
- Every digest in `timing` is a **retention root** and must have an `objects` record of category `timing` (the existing "object records match the roots" invariant, unchanged). A song id must name a retained song; a revision record is never removed from the list (retirement changes `state`; removal is an explicit operator action below).
- **Why in the catalog and not a new file.** The catalog is already the one atomic commit; keeping the entity records there gives a single commit point and one reference-integrity check for "this build pins that revision", and adds no file kind, no pointer and no second recovery path. The cost is catalog size, bounded by the per-song and total limits and measured in T0 (escape hatch if T0 fails: a per-song immutable *index* document referenced by one digest per song, a pure refinement under a later format number).

### 4. Format and compatibility strategy

**Principle: every document and every archive is written at the lowest format number whose reader can interpret its content.** The format is a deterministic function of the content, not of history.

| Artifact | Format 1 (unchanged) when | Format 2 when |
|---|---|---|
| `catalog.json` | `timing` would be empty **and** no retained build pins a revision | any timing entity exists or any retained build carries a timing pin |
| build document | no timing pin | it carries a `timing` block (a pin) |
| intent document | the operation is an existing kind | the operation is a timing kind (`observe`, `candidate`, `approve`, `retire`, `discard`, `reset`) |
| marker, `selection.json`, receipts, restore records, tombstones, objects | always (layout, selection and evidence do not change) | never |
| archive manifest | the archive carries no timing block | it carries a `timing` block |
| timing document `schema` | independent of the above: 1 until a later change | |

Consequences, each of which is a V4T test:

1. **Operators who never learn timing see byte-identical files.** No migration runs; format 1 documents are not rewritten and `schema.MIGRATIONS` stays empty. A V4.3 release and a V4T release produce identical stores and archives for a library with no timing data.
2. **The "migration" is a catalog commit.** The first timing commit writes a format 2 catalog by the existing atomic rename. There is no intermediate state, no in-place rewrite, no second file to reconcile and **no separate interrupted-migration recovery**: before the rename the format 1 catalog stands; after it, format 2. A crash leaves one or the other, proven by the existing killed-child-process boundaries applied to the new transactions.
3. **An older release refuses explicitly and changes nothing.** A format 1 reader meeting a format 2 catalog raises `UNSUPPORTED_FORMAT` (`check_format` runs before the strict key check), the store is unavailable with the "update Cue; the data is preserved unchanged" message, the V1 USB-only workflow is unaffected (ADR 0036 rollback case 2), and nothing is read-modified, rewritten, collected or deleted. A format 2 intent left by a crash is refused by the same `check_format`. **Timing documents are never reinterpreted by a release that predates them**, because it cannot reach them: the catalog, the only way in, is refused first.
4. **A newer release reads older data.** A format 2 reader reads format 1 and format 2 documents (it is the only reader that ever writes 2). It never rewrites a format 1 document in place.
5. **Downgrade is a refusal, not a conversion.** Rolling back the software after timing data exists makes the V2 library unavailable to the older release, with all data intact and exportable by a release that understands it (the ADR 0036 consequence, stated for timing). The explicit operator-authorised **reset of learned timing** (MANAGEMENT, ADR 0040) returns the catalog to format 1 on its next commit **only if** no retained build pins a revision; pinned revisions are never removed by reset.
6. **Unknown and unsupported content is refused, never partially interpreted.** An unknown key in a format 2 catalog or build is `STORE_CORRUPT` (existing rule); a timing document with an unknown key, enum value or newer `schema` is refused and **protects its object** (unknown is not absent, collection aborts); a build pinning a revision whose document cannot be read is not ready. Opaque `capabilities.reserved` fixtures are **not** repurposed: real timing data never travels in `reserved`, and a V4T release keeps any reserved metadata exactly as V4.3 does (preserved, reported, never interpreted).
7. **Adding to a format later** (a field, an enum value, a document kind) is a new format number for the container it changes, or a new timing document `schema`; there is no "ignorable extension" mechanism, because best-effort reading is the failure mode this ADR exists to exclude.
8. **A release must support every format it ever wrote** (ADR 0037's rule, extended to the store). T0 commits **golden format 1 fixtures** (a store tree and an archive written by the V4.3 code, byte for byte) before any change, and every later release must open the first and restore the second.

### 5. Archive format 2

The archive manifest gains one required key in format 2, `timing` (absent from format 1): `{profiles: [{song_id, revision_id, index, digest, state}], candidates: [...], observations: [...], passages: {song_id: {key: cue_id|null}}, pins: [{song_id, revision_id, digest}]}`. Timing documents travel as **ordinary archive assets** (digest-keyed chunks, their size and chunk digests in `assets`, verified by the existing read-back), so the container, chunking, completion marker, verification and the FAT32 rules are unchanged.

- **Profile `performance`** (written from a published build): carries only the approved revisions the build pins (`profiles`, `pins`) and the build's capability requirements. The validator **refuses candidates and observations in a performance archive** (the existing "no creative working data" rule, extended). It never needs learning recordings, candidates, estimator data or a creative engine.
- **Profile `full`**: additionally carries retained observations, candidates, all approved revisions with state, and the passage association.
- **Written at the lowest format**: a library or build with no timing data exports a **format 1 archive, byte for byte as V4.3**, so an older release can still restore it. An archive that carries timing is format 2 and an older release refuses it with `ARCHIVE_UNSUPPORTED_FORMAT` before reading the manifest further.
- **A newer release restores every earlier archive** (format 1 unchanged; golden fixtures, T0).
- **Restore** validates the manifest and every timing document before staging anything; an unsupported timing `schema` or an unknown value refuses the **dependent songs as a unit** (reported with a stable code and the song named), never a partial profile; independent songs follow the existing plan. Revisions are deduplicated by digest; **an equal `revision_id` with a different digest is a conflict, never an overwrite**: the restored copy receives a new `revision_id` and only the restored build's pin is rewritten; passage `cue_id` values are remapped with the existing cue remapping. Restore never activates a build, never starts audio and never promotes a candidate.

### 6. Transactions and recovery

Timing writes are ordinary transactions of the existing machine (staging, durable intent, objects, intent update, atomic catalog replace as the commit point, directory sync, clear intent), new intent kinds `observe`, `candidate`, `approve`, `retire`, `discard`, `reset`. Per operation:

- **Observe** (REHEARSAL, explicitly started and stopped run): one transaction adding one observation and, if the learning layer supplies it in the same call, the evolved candidate; the learning layer **must condense before the commit if a bound would be exceeded**: the store enforces the bound and refuses an over-bound commit with a stable code (`TIMING_BOUND_EXCEEDED`), never trimming silently and never growing.
- **Approve** (REHEARSAL or CREATIVE, idle, against a fresh revision, ADR 0040 O4): one transaction adding an approved revision (new `revision_id`, `index` = last + 1, `supersedes` = the previous approved one) from the exact candidate digest the operator reviewed; a stale candidate refuses. It **does not touch any build, selection, asset or earlier revision**, regenerates nothing and activates nothing.
- **Retire and return to an earlier revision** (idle, explicit): a `state` change in the catalog record and, for "return", a new approved revision whose document equals the earlier one (same digest, so no bytes are duplicated). Earlier approved revisions stay retained and selectable.
- **Discard** (a candidate or observation) and **reset** (MANAGEMENT, confirmed) remove *working* data only and are the operator-authorised removal of ADR 0020/0031, with a review and revalidation; approved revisions referenced by any build, or any approved revision at all unless the operator separately and explicitly removes it, are never removed by reset.
- **Publish** gains an explicit per-song choice of pin (including "none") and a pin refuses unless the document exists, matches its digest and verifies by hash; the build's retention digests gain the pinned document digests, so assets already stored are reused and **no audio is copied or regenerated**. Activation is unchanged.
- **PERFORMANCE has no write path**: every timing mutator also receives the mode and idleness and refuses `PERFORMANCE` (stable code `TIMING_WRITE_FORBIDDEN`), as defence in depth; the authority remains the mode machine (ADR 0016, 0039) and the V2T controller contract, which this ADR does not implement.
- **Recovery** is the existing recovery: the intent names the digests the transaction needs; an intent whose commit did not happen is abandoned and its staged objects disposed; one whose commit happened is cleared; an uncertain commit stays unresolved until `reconcile()` (ADR 0036 PR 28). Timing documents unreferenced after recovery are disposable like any unreferenced object, and **timing documents of a not-yet-committed transaction are protected by the intent**.

### 7. Retention, accounting and storage pressure

- **Roots (derived, never stored):** every digest in `timing` (observations, candidates, approved revisions), every pin of every retained build (published, active, previous), and the digests of pending intents. `derive_roots` and the management inventory use the same graph (PR 28 F05).
- **Category.** Timing documents are recorded under the category `timing`; it is accounted in the shared ledger, shown in the storage view in musical terms, and subject to the existing admission rules, the authoritative reserve and the **unchanged 85 % LOW and 95 % CRITICAL thresholds**. A storage ceiling for the category is a policy value (provisional, T0), a limit never an allocation.
- **Bounds (provisional starting values, fixed or replaced by T0 evidence, enforced at commit):** per song, retained observations (starting proposal 32, each at most 8 KiB), candidate versions (4, each at most 32 KiB) and approved revisions (64, each at most 32 KiB); per catalog, songs carrying timing data and total timing bytes; the catalog stays well below the existing 32 MiB document bound (T0 worst-case target: below a quarter of it). Over a bound: the commit is refused with a reason and a way forward (condense, discard working data, retire and explicitly remove an unpinned revision); **nothing is deleted to make room and the store never grows silently**. Lowering a limit in a later release never deletes data: an over-limit store simply refuses growth and says so.
- **Storage pressure.** Admission failure (reserve would be breached, CRITICAL) refuses a *new* observation or candidate with the existing refusal vocabulary; approval is refused the same way if it cannot be admitted. Automatic collection considers only **objects no root names** (abandoned staging, superseded unreferenced candidate versions beyond the bounded history, objects of abandoned transactions). **Candidates, observations and approved revisions are never auto-collected, condensed behind the operator's back or removed by pressure.** Reclamation review lists timing working data and unpinned revisions as explicit, revalidated, operator-confirmed candidates for removal, with their backup state, like songs.
- **Per-song and per-profile retention view** (A118): the inventory gains a timing section per song: observation count and total bytes, candidate versions, approved revisions with `index`, `state`, "pinned by N published builds, active or previous", bytes, and whether a verified Full and a verified Performance backup cover them. The ZenPad presentation is V11; V4T supplies the logical view and the `inspect.library` data only.
- **No continuous recording and no manual file housekeeping.** Raw rehearsal audio is not a timing entity and is never retained as a consequence of timing; a capture is a different, explicitly retained creative entity (`capture` extension root, unchanged).

### 8. Backup, coverage and freshness

- **Dependency closure is the existing closure.** Inventory gives the song's timing documents their digests with a role: **approved revisions pinned by any retained build that includes the song's latest revision are `PLAYBACK`**; retained observations, candidates and all other revisions are `EDITABLE` (full project). The unchanged coverage rule (`play_digests <= receipt.closure`) then yields the required guarantee: **a receipt that lacks a needed profile revision cannot report that revision backed up**; with the Performance profile it is `PARTLY_BACKED_UP` or `NOT_BACKED_UP` until a backup carrying the pinned revision verifies.
- **Fingerprints** gain a timing component **only when timing dependencies exist**, so every V4.3 receipt, and every song without timing, keeps its fingerprint byte for byte (a V4T regression test compares them with T0's goldens). The playback fingerprint covers the pinned `(revision_id, digest)` set; the editable fingerprint additionally covers observations, candidates, retired revisions and the passage association. A new approval does not invalidate a Performance receipt of a build that does not pin it (the build is immutable), but it does change the song's Full fingerprint, so a Full backup is correctly "changed since backup".
- **Freshness and read-back** (ADR 0037): timing documents are archive assets, read back and hashed with every other asset before `COMPLETE`.
- **Capability honesty on restore.** A build that pins a profile derives the required capability `adaptive_timing` (a name reserved by this ADR; `PLAYBACK_CAPABILITIES` does not contain it until the capability is built and qualified, so **every release before ADR 0038's implementation reports the missing capability and refuses playback of that build**; it is never silently reinterpreted as free-running). The refusal is visible in `inspect.library` and the restore result. **Following an explicitly authored fallback** (spec §11.6) needs the per-cue timing behaviour and fallback model that ADR 0041 defines and V5T implements; until then V4T refuses rather than follow an unmodelled fallback. When V5T lands, required capabilities are derived per cue (a cue with an authored free-running fallback does not require it) under the same format rule (item 4.7).
- **Layer timing behaviour, approved fallback and authored layer gain** belong to the arrangement (the domain manifest, its own `schema_version`) and are persisted by **V5T and V7T** under the compatibility rule of section 4. V4T persists none of them; its archives and receipts need no change for them now, and the golden fixtures keep that future evolution testable.

### 9. Implementation boundary (V4T)

V4T persists, retains, accounts, backs up, restores and *views* timing entities. It implements no tempo or beat detection, no learning, weighting or condensing, no live capture, no musical clock, no stretching, no scheduling, no V2T operations or mode transitions, no Android UI, and no physical experiment. Documents used by tests are synthetic fixtures. The domain model gains the pure logical entities and validators (`cue/domain/timing.py`) and nothing in `cue/` that plays audio or reads the controller changes.

## Alternatives considered

| Alternative | Verdict |
|---|---|
| **A. Add `timing` keys to format 1 documents and keep the number 1** | Rejected. A format 1 reader would call it `STORE_CORRUPT` instead of "update Cue", the number would mean two things, and it is the silent mutation ADR 0040 and spec §11.6 forbid. "Nothing has shipped" is not a durable basis for it (context 8). |
| **B. Add `capture`-style timing kinds to `RESERVED_KINDS` and keep format 1** | Rejected. It would work mechanically (an unknown kind already refuses collection) but the *reader vocabulary of format 1 would change*, so two releases would disagree about what "format 1" is; and it repurposes the fixture mechanism as a timing schema without a document definition, the undocumented schema this PR must not create. |
| **C. Store timing data in `capabilities.reserved` or the archive `creative` block** | Rejected. They are opaque, 64 KiB bounded, unvalidated, preserved-never-interpreted: exactly the wrong properties for entities the product must validate, account, retain and pin. |
| **D. Eager format 2 for everything (marker, catalog, builds, intents, selection) and a migration run on upgrade** | Rejected. It forces every operator, including those who never learn timing, through a one-way upgrade; rewrites immutable (0444) published builds; creates an interrupted-migration state; and makes any rollback lose the library for no benefit. The lowest-format rule gives the same safety for the data that needs it and none of that cost. |
| **E. A separate `timing/` directory with its own marker, pointer and transactions (a parallel timing store)** | Rejected. A second commit point makes "this build pins that revision" a cross-store reference without atomicity, duplicates recovery, accounting and backup coverage, and an unaware older release could keep operating on the library while ignoring the timing store, with builds pinning revisions it cannot see. |
| **F. SQLite or another embedded database for timing** | Rejected (ADR 0036 evidence unchanged): no concrete requirement the file model cannot satisfy; a journal side file in a file-copy recovery baseline; a binary format and a migration mechanism; and no correctness advantage once references are derived. Kept as ADR 0036's documented fallback only if T0 measurement shows a query need. |
| **G. Mutable per-song timing file rewritten in place** | Rejected: breaks immutability of approved revisions, content identity and pinning, and has a torn-write window the content-addressed objects do not. |
| **H. Per-song immutable index documents from the start** | Not selected for now: one more document kind and a level of indirection to avoid a catalog size problem T0 has not shown. Kept as the measured escape hatch (section 3). |
| **I. Store floats and let readers round** | Rejected: cross-platform canonical hashing of floating point is a standing source of identity bugs; integers with fixed units are exact. |
| **J. Retain raw rehearsal audio and re-derive profiles** | Rejected (ADR 0040): storage, privacy, continuous-recording concern; makes a performance backup depend on learning recordings. |

## Failure modes

| Failure | Behaviour |
|---|---|
| Crash or power loss before the catalog rename of any timing transaction | Old catalog stands; intent recovered; staged timing objects disposed; nothing partial visible |
| Crash after the rename, before the intent is cleared | Harmless: intent cleared on recovery |
| Uncertain commit (durability not confirmed) | Existing `reconcile()` rules: unresolved across restarts, nothing deleted, writes refused until resolved |
| Older release opens a format 2 store | `UNSUPPORTED_FORMAT`, store unavailable, data and V1 workflow untouched |
| Newer-than-known format or timing `schema` | Refused with an update message; preserved; never rewritten or collected |
| Malformed or hostile timing document, digest mismatch, missing object | Document refused; its object protected; dependent build unready; collection aborts rather than assume absence |
| Bound or reserve would be exceeded | Commit refused with a reason; nothing deleted, nothing grown |
| Restore into an appliance lacking the capability | Restored and verified; build reported with the missing capability; playback refused; nothing activated or played |
| Archive written by V4T restored by an older release | `ARCHIVE_UNSUPPORTED_FORMAT` before the manifest is read further |
| Archive with unsupported timing schema | Dependent songs refused as a unit with the song named; others restore as planned |
| `revision_id` collision with different digest on restore | Never overwritten; restored under a new identity, the restored build's pin rewritten |
| Timing write attempted in PERFORMANCE, during playback or stale | Refused (`TIMING_WRITE_FORBIDDEN` / existing stale and busy codes); nothing written |

## Retention, immutability and activation guarantees (restated as testable properties)

Approving a revision changes no existing document and no byte of any asset; a published build's `manifest_sha256`, pins and gains are identical before and after; the active and previous selection are unchanged; a new publication that pins the new revision adds the new build document and (at most) the small timing document and stores every unchanged audio object once; activation remains the separate idle-only selection; every approved revision that any retained build pins survives garbage collection, storage pressure and reset.

## Consequences

One new document family stored in the existing object store, one catalog format (2) used only when needed, one archive format (2) used only when needed, and no new file kind, pointer, process, dependency or database. Operators who never learn timing are unaffected byte for byte. The cost is a long-lived commitment to the timing document schema (readers support every `schema` ever written), catalog growth bounded by limits that must be measured, a one-way rollback consequence (a release that predates timing refuses the library until updated, data intact), and a coverage fingerprint extension that must prove it leaves V4.3 receipts valid.

## Owner decisions required

1. **Accept or amend the representation:** timing documents as content-addressed objects of category `timing`; store-independent, identity-free, integer-only canonical JSON.
2. **Accept or amend the compatibility rule:** catalog, build, intent and archive written at the lowest format that can express the content (format 2 only when needed), rather than an eager migration or an in-place format 1 extension. If the owner prefers a one-way ratchet (a store that ever held timing data stays format 2), this changes only item 4.5.
3. **Accept or amend the capability name `adaptive_timing`** as the derived requirement of a build that pins a profile, and that V4T refuses rather than follows an unmodelled fallback until V5T.
4. **Accept or amend the provisional limits and the T0 gate:** the starting bounds above are proposals; V4T implementation starts only after T0 measurement and the owner's confirmation of the limits.
5. **Confirm the golden-fixture rule:** committing V4.3 format 1 store and archive fixtures as permanent compatibility evidence before any change.
6. **Decide whether to authorise V4T** after reviewing this ADR. Accepting it authorises nothing by itself; ADR 0042 stays Proposed and destructive formatting stays disabled.

## Acceptance gates

- **Contract gate (no hardware):** owner decision. Testable with synthetic fixtures, the existing store, archive and backup test rigs and killed child processes.
- **Technology gate:** T0 measurement (below) and the owner's confirmation of limits.
- **Qualification (separate, never a contract gate):** power loss and ENOSPC on the OptiPlex SSD for the timing commit (A21, A22 extended); clean-instance restore of a timing-dependent performance, including one on an appliance lacking the reference input, on real media (A46, A117); real rehearsal accumulation over several sessions (I34). All NOT RUN.

## Validation (V4T, in this order)

**T0, before any code change to the store.** (a) Commit golden fixtures: a format 1 store tree and a format 1 archive written by the current code, and a test that the current reader opens and restores them. (b) A prototype under `tests/prototypes/` (not runtime code, as I15 and I17 were) that generates worst-case *synthetic* timing documents, measures catalog size, open and commit time, `fsync` cost, archive size, recovery time and catalog behaviour at 1,000 songs, and reports the limits it supports. (c) A killed-child-process run of the prototype transaction at each boundary. The owner confirms limits on that evidence. Real timing data is not needed and not created.

**Then (V4T implementation, after acceptance):** TDD against the planned scenarios in `features/v2/`: domain entities and validators; document validation and canonical identity (including hostile corpora); catalog format 2 encode/decode and the lowest-format rule; build pin and readiness; intents and the killed-child boundaries for every new operation; retention roots, collection and storage pressure; the inventory and coverage extension including the V4.3 fingerprint regression; archive format 2 export, verification, adversarial corpus, restore (clean instance, conflict, missing capability, newer-format refusal, golden format 1 restore); the older-release refusal (a frozen format 1 reader fixture refusing a format 2 store and archive without writing).

## Explicitly not decided

The learning, weighting and condensing algorithm; estimator, tracker, stretcher and any DSP or ML library; the final numerical bounds (T0); the fields beyond the logical sections above (finalised against synthetic fixtures at review of T0); the transition-kind vocabulary beyond a small closed set including `unknown`; passage landmark identity (V7T); the arrangement-level timing behaviour and fallback model (V5T); controller operations and mode transitions (V2T); the ZenPad presentation (V11); and whether any release lowers a format automatically beyond the rule above.
