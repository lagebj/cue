# Timing documents: normative schema, canonical serialisation and identity (V4T step T1)

Status: **implemented as pure domain code in `cue/domain/timing.py` (T1, owner-authorised 2026-12-28; the PR that adds this file); nothing persists, publishes or plays it.** This is the one normative description of the timing document format of [ADR 0043](adr/0043-timing-profile-persistence-and-archive-compatibility.md) (Accepted). Examples and fixtures illustrate it and never override it. If this text and `cue/domain/timing.py` disagree, that is a defect to report, not a choice between them.

What exists after T1: immutable domain values, strict validators, canonical bytes, content digests, the portable structure digest, pure approved-revision verification and the published-pin value. What does **not** exist (T2 to T6, unauthorised and unstarted): store format 2 and `enable_timing`, transactions and retention roots, the `timing` storage category, backup viability admission, archive format 2, publication integration, controller operations and modes, and everything that estimates, tracks, learns, captures, stretches or plays. `adaptive_timing` is **not** a supported playback capability (`PLAYBACK_CAPABILITIES` is unchanged). Passing the T1 tests establishes document and structural validity only: not playback readiness, not qualification (A21, A22, A42, A46, A117 hardware, I34 and OptiPlex workload qualification remain NOT RUN).

## 1. The six kinds of timing knowledge (never one mutable record)

| # | Meaning | Domain value | Persists as (later) |
|---|---|---|---|
| 1 | Raw working knowledge: one completed rehearsal run | `TimingObservation` | document `timing-observation` |
| 2 | Candidate knowledge | `CandidateProfile` | document `timing-candidate` |
| 3 | Approved musical knowledge, self-contained | `ApprovedProfile` | document `timing-profile` |
| 4 | Immutable approved **meaning** (which profile, about which song structure, with which passage associations) | `ApprovedRevisionDocument` | document `timing-revision` |
| 5 | Logical approved revision identity | `LogicalRevision` (`revision_id` UUIDv4, `revision_digest`, `profile_digest`) | catalog record (T2) |
| 6 | Published dependency | `PublishedTimingPin` (`song_id`, `revision_id`, `revision_digest`) | build document (T3) |

Identities are never conflated. **Content identity** = SHA-256 of one document's canonical bytes. **Approved meaning identity** = the digest of the revision document (it covers the profile digest, the structure context and every association). **Logical revision identity** = `revision_id`, a UUIDv4 that is **never derived from or compared as a digest**. Two logical revisions may share identical document bytes ("return to an earlier revision") without becoming one revision; two revision documents may share one profile document and stay two approved meanings. Candidates are never promoted by this module: nothing in it approves, merges, learns or condenses.

## 2. Canonical serialisation (the compatibility contract)

A document is the **exact byte string** below; its digest is `SHA-256(bytes)`, lowercase hex. A reader in any language must produce and accept exactly these bytes.

- UTF-8, and in fact **ASCII**: every non-ASCII character would be written as a `\uXXXX` escape with lowercase hex, but valid documents contain none (text is printable ASCII, section 5). The only escapes a valid document contains are `\"` and `\\`.
- JSON object keys **sorted** by code point (the same order as Python `sort_keys=True`), **no insignificant whitespace** (separators `,` and `:`), no trailing newline.
- **Integers only**, written in plain decimal without a sign for non-negative values, leading zeros, fraction or exponent. No floating point, no NaN, no infinity, no `-0`.
- `null` only where the schema allows it; booleans appear nowhere.
- Arrays keep their order. **Where a collection is semantically unordered, its canonical order is part of the contract** and a document in another order is refused, never reordered: passages ascending by key number; transitions ascending by (target key number, kind); uncertainty codes ascending as strings; source digests ascending as strings; associations ascending by key number.
- Deterministic and independent of platform, process, hash randomisation and appliance identity (tested with different `PYTHONHASHSEED` values).

**Encoding versus accepting.** `encode_document(obj)` encodes a newly constructed, valid domain object (re-validating it; nothing is trusted because it is an instance). `decode_document(bytes)` validates the exact bytes of an existing immutable document: valid content in any other byte layout (whitespace, key order, escapes, non-ASCII, `-0`, trailing newline) is **refused `NOT_CANONICAL`**, never rewritten into a different identity. `content_digest`, `document_digest`, `verify_content_digest`, `validate_document` complete the pure operations. The V4.3 canonical representations are untouched.

Golden vectors (`tests/fixtures/timing/`, with `MANIFEST.json`, regenerated by `generate.py` and cross-checked with `sha256sum`) cover all four kinds and the structure description; their digests are also pinned as literals in `tests/test_timing_canonical_identity.py`. Changing a committed vector is a format change (a new `schema`), never a fixture update.

## 3. Envelope and the four bodies

Every document is a JSON object with exactly `schema` (integer, **the minimum reader version that can interpret it**; this reader supports `1`), `kind`, and the kind's body. There is no extension field, no free metadata, no unknown-key tolerance and no "ignorable" extension mechanism.

`passage` (shared): `key`, `opening{tempo_mbpm|null, pulse_confidence_ppt}`, `tempo{min_mbpm, median_mbpm, max_mbpm}`, `variation_ppt`, `subdivision{pulses_per_beat, confidence_ppt}`, `transitions[{to, kind, confidence_ppt}]`, `confidence_ppt`, `quality{beats_observed, dropouts, usable_ppt}`, `uncertainty[code]`.
`algorithm`: `{name, version}`.

| kind | body keys |
|---|---|
| `timing-observation` | `run{run_id, duration_ms, ended{clock, date}}`, `source{mode, reference_class}`, `estimator` (algorithm), `passages[passage]` |
| `timing-candidate` | `lineage{based_on|null, algorithm, observation_count, usable_ppt, sources[digest]}`, `passages` |
| `timing-profile` | `provenance{algorithm, observation_count, usable_ppt, sources[digest]}`, `passages` |
| `timing-revision` | `profile` (digest), `context{structure, cue_count}`, `associations[{key, cue_ordinal|null}]`, `provenance{algorithm, observation_count}` |

An **observation** contains no recorded audio, samples, beat-position history, beat anchor, beat phase (absolute or relative), live tracking state, hardware identifier, path, or local song, cue, layer or asset identity: **no field exists that could hold one**, at any nesting level, and an unknown field is a refusal. Its `estimator` states what produced it; it never instructs Cue what to load or run. An **approved profile is self-contained**: nothing it needs is in an observation, a candidate or a recording. `sources` are informational digests (candidate or observation documents) that **need not resolve**; a profile or candidate whose sources no longer exist is exactly as valid. Nothing promotes a candidate. `lineage.based_on` is the digest of the approved **revision** document the candidate evolved from.

### Units and exact ranges (inclusive; integers only)

| Field | Unit | Range |
|---|---|---|
| `tempo.*_mbpm`, `opening.tempo_mbpm` | milli-beats per minute | 20,000 to 400,000 |
| `variation_ppt`, every `*_confidence_ppt`, `confidence_ppt`, `usable_ppt` | parts per thousand | 0 to 1,000 |
| `run.duration_ms` | milliseconds | 1 to 86,400,000 |
| `beats_observed`, `dropouts`, `observation_count` | count | 0 to 1,000,000 |
| `pulses_per_beat` | pulses | 1 to 16 |
| `context.cue_count` | cues | 1 to 4,096 |
| `cue_ordinal` | zero-based index into the song revision's ordered cue list | 0 to 4,095, and below `cue_count` |

These bounds say a **value is representable**. They are not a claim that any estimator or adaptive engine is qualified throughout them. Nothing is clamped, rounded or repaired.

Relations: `min_mbpm <= median_mbpm <= max_mbpm` (`INVALID_TEMPO_ORDER`); an opening prior carries **tempo only** (no phase, downbeat, alignment or permission to start) and, when present, lies within the passage's `[min, max]`; an absent prior is `tempo_mbpm: null` with `pulse_confidence_ppt: 0` (`INVALID_OPENING_PRIOR`).

### Closed vocabularies (a new value needs a new `schema`)

- `source.mode`: `reference_only`, `reference_with_playback`.
- `source.reference_class` (a **class of signal**, never a device, port or interface): `kick`, `kick_and_snare`, `drum_submix`, `band_mix`, `other`.
- `transitions[].kind`: `unknown`, `continues`, `speeds_up`, `slows_down`, `changes`, `pauses`. Transitions are **evidence** of how the band moved; they are never instructions. (Replaces the T0 prototype's `breakdown`, `build` and `stop`, which describe dynamics or the end of the song rather than timing.)
- `uncertainty[]`: `contradictory`, `insufficient_evidence`, `unsupported_situation`.
- `run.ended.clock`: `reliable`, `unreliable`, `unavailable` (the archive's own vocabulary).

### Date and clock convention

`run.ended.date` is **UTC `YYYY-MM-DDTHH:MM:SSZ`** (the archive's `created` convention, one-second resolution), a real calendar instant (leap years honoured; year 0001 to 9999; `Z` only; no offset, no lowercase), or `null`. `reliable` requires a date; `unavailable` requires `null`; `unreliable` permits either (the value is then only a hint). It is informational: never an identity, never an ordering input.

### Provenance text convention

`algorithm.name` and `algorithm.version`: 1 to 64 **printable ASCII** characters (`0x20` to `0x7E`), no leading or trailing space (`INVALID_PROVENANCE`). Descriptive only: never parsed, interpreted, looked up or executed. Restricting text to ASCII removes normalisation, confusable and control-character hazards and keeps the saturated maximum document inside the accepted byte bounds (section 6).

## 4. Passages, transitions and associations (invariants)

- **Keys** are document-local: `p0` to `p39`, canonical (no leading zeros), unique, ascending. They name no cue, song or layer. Keys need not be contiguous.
- **`p0` is the whole-song passage** and is required in every document (first, once). It is the song-level timing; `p1` to `p39` are passages that the revision document associates with cues. `p0` takes no part in transitions (it has none, and none leads to it); a self-transition is a legitimate repeat. Song-level and passage-level timing are separate: no song has one fixed BPM.
- **Transitions** (at most 4 per passage) are unique per (target, kind), ordered, and every target must be a passage **of the same document** (`DANGLING_TRANSITION_TARGET`).
- **Associations** (revision document): exactly one per profile passage key, none missing, none extra, ascending. `p0` maps to `null` (whole song); every other key maps to the **ordinal position** of a cue in the exact song revision, below `context.cue_count`. Several passages may map to one cue. **No unassociated passage is permitted**, so an incomplete or ambiguous mapping is never read as an approved one (`INVALID_ASSOCIATION`, `INVALID_ORDINAL`). No landmark model: that is V7T.
- **Approved meaning is immutable.** Changing any association, or approving the same knowledge against a changed song structure, produces a different revision document and therefore a different meaning identity.

## 5. Structural limits and byte limits (independent)

| Limit | Value | Refusal |
|---|---:|---|
| Observation, candidate, approved profile document | 32 KiB (32,768 B) | `BYTE_LIMIT` |
| Immutable revision document | 4 KiB (4,096 B) | `BYTE_LIMIT` |
| Passages per document (p0 to p39); associations per revision | 40 | `STRUCTURAL_LIMIT` |
| Transitions per passage | 4 | `STRUCTURAL_LIMIT` |
| Uncertainty codes per passage | 3 | `STRUCTURAL_LIMIT` |
| Informational source digests | 64 | `STRUCTURAL_LIMIT` |
| JSON nesting depth (a valid document nests five levels) | 8 | `NESTING_TOO_DEEP` |

Both kinds of limit are checked independently and have their own code. A small document over a structural limit is refused structurally; a structurally valid document over its byte limit is refused by the byte limit; **nothing is truncated, dropped or repaired to fit**. Input over 32 KiB is refused `BYTE_LIMIT` before it is parsed.

**Reconciliation with the T0 measurements (final schema, measured by `tests/test_timing_documents.py`).** Saturated maximum documents (40 passages each with 4 transitions, 3 uncertainty codes and every integer at its maximum; 64 source digests; 64-character provenance text consisting entirely of characters that need escaping): observation **25,462 B**, candidate **29,679 B**, profile **29,602 B** (each of 32,768), revision **1,885 B** (of 4,096). The T0 assumption (saturated maximum about 29 KB and 1.8 KB) **holds** under the final fields; **no limit was raised or weakened**. A consequence: with these accepted bounds no structurally valid document can exceed its byte bound, so the byte limit is a second, independent defence (exercised at its exact boundary with padded input and with the limit lowered under test), not a reachable consequence of the structure.

**Retention policy constants** (defined in `cue/domain/timing.py` for later work packages; **T1 enforces none of them**): 12 observations, 3 candidate versions, 16 approved revisions (including retired) per song; 47 unique timing documents per song; 512 timing-enabled songs per store; 24,064 logical document references; 1 GiB timing category ceiling; 8 MiB catalog engineering target; 16 MiB admission ceiling; 32 MiB hard document limit (unchanged). Aggregate retention, accounting and admission are T2 and later.

## 6. Stable refusal codes

Every refusal is a `TimingError` with a stable `code`, a `path` and a message. Expected malformed input never surfaces as `TypeError`, `KeyError`, `ValueError`, `OverflowError` or `RecursionError`.

| Class | Codes |
|---|---|
| Bytes and syntax | `INVALID_JSON`, `INVALID_UTF8`, `DUPLICATE_KEY`, `NESTING_TOO_DEEP`, `NOT_CANONICAL` |
| Envelope | `UNKNOWN_KIND`, `WRONG_KIND`, `UNSUPPORTED_SCHEMA` (a newer schema is refused whole, never downgraded) |
| Shape | `UNKNOWN_FIELD`, `MISSING_FIELD`, `INVALID_OBJECT`, `INVALID_TYPE` |
| Values | `INVALID_ENUM`, `INVALID_UUID`, `INVALID_DIGEST`, `INVALID_DATE`, `OUT_OF_RANGE`, `INVALID_PROVENANCE`, `INVALID_IDENTITY` |
| Musical relations | `INVALID_TEMPO_ORDER`, `INVALID_OPENING_PRIOR`, `INVALID_PASSAGE_KEY`, `DUPLICATE_PASSAGE_KEY`, `MISSING_SONG_PASSAGE`, `DANGLING_TRANSITION_TARGET`, `INVALID_TRANSITION`, `INVALID_ASSOCIATION`, `INVALID_ORDINAL` |
| Bounds | `STRUCTURAL_LIMIT`, `BYTE_LIMIT` |
| Song context | `UNKNOWN_SONG`, `UNKNOWN_SONG_REVISION`, `MISSING_ASSET`, `INVALID_CONTENT_REFERENCE`, `INVALID_STRUCTURE` |
| Approved revision verification | `DOCUMENT_MISSING`, `DIGEST_MISMATCH`, `STRUCTURE_MISMATCH`, `IDENTITY_MISMATCH` (plus `WRONG_KIND`, `UNSUPPORTED_SCHEMA`, `INVALID_ASSOCIATION`, `INVALID_ORDINAL` and the document refusals above) |

**Decode order** (the first failing step reports): bytes type; input over 32 KiB; UTF-8; nesting depth; JSON syntax, NaN or infinity, duplicate keys; root is an object; `schema` and `kind` present, `schema` an integer, a newer schema (`UNSUPPORTED_SCHEMA`), schema below 1, `kind` known and as required; the kind's byte limit; the body (object shapes, then structural limits, then values and relations); finally the canonical byte comparison. Integers of more than 24 digits are never parsed as such: they are out of range.

## 7. Portable structure identity (the approval binds one exact song revision)

`portable_structure_digest` is **SHA-256 over the canonical JSON (section 2) of**

```
{"cues":[{"layers":[{"bus":<text>,"content":<64 hex>,"extent":<value>}, ...],"termination":<value>}, ...],"kind":"cue-timing-structure","version":1}
```

(keys shown sorted). It includes the **cue order**, each cue's **termination**, the **layer order and structure**, each layer's **bus** and **extent**, the referenced audio's **SHA-256 content digest** (never an asset identity) and the explicit **structure identity version** (1) plus a domain-separating `kind`. It excludes the store identity, song, song-revision, cue, layer and asset identities, every label, paths, the rest of the library, catalog generation and publication or restore history. It is computed from the exact requested published song revision of the existing domain model (`song_revision_structure(library, song_id, song_revision_id)`); a missing song or revision is refused (`UNKNOWN_SONG`, `UNKNOWN_SONG_REVISION`), **the latest revision is never substituted** and a draft is never a revision; a layer whose asset is missing or whose digest is not a valid SHA-256 is refused (`MISSING_ASSET`, `INVALID_CONTENT_REFERENCE`); a revision with no cues or more than 4,096 is refused (`INVALID_STRUCTURE`).

Consequences, all tested: identical under a restore-style remapping of every local identity and label and under unrelated library changes; different after any change of cue order, cue addition or removal, termination, layer order or structure, audio content, bus or extent. It is a **distinct, explicitly scoped identity**; the V4.3 library fingerprints and `export_identity` are unchanged.

**Evolution.** The structure identity version is bound to document `schema`: schema 1 means structure version 1. A different structure definition requires a newer `schema` of the revision document (older readers refuse it as `UNSUPPORTED_SCHEMA`); a release must keep verifying every schema it has written.

## 8. Approved revision verification (pure) and the pin

`verify_approved_revision(...)` takes the revision bytes and expected digest, a `profile_lookup(digest) -> bytes | None` supplied by the caller (T1 opens no file and locates no object), the library and the exact `song_id` and `song_revision_id`, and optionally the expected profile digest, a `LogicalRevision` and a `PublishedTimingPin`. It checks, in order: revision digest; revision kind, schema and bounds; profile named by the revision is present, matches its digest and has the right kind, schema and bounds; associations correspond to the profile's passage keys and ordinals fit the declared `cue_count` (also enforced when the revision is decoded); declared cue count equals the actual song revision; structure digest equals the actual song revision's; supplied logical-revision and pin metadata agree with the expected identities. Refusals are distinct: **missing** (`DOCUMENT_MISSING`), **wrong kind** (`WRONG_KIND`), **unsupported schema** (`UNSUPPORTED_SCHEMA`), **digest mismatch** (`DIGEST_MISMATCH`), **invalid association** (`INVALID_ASSOCIATION`, `INVALID_ORDINAL`), **structure mismatch** (`STRUCTURE_MISMATCH`), **identity mismatch** (`IDENTITY_MISMATCH`). It returns a `VerifiedApprovedRevision` **only when the complete approved meaning verified**; there is no partial result, nothing is repaired or reinterpreted, and no observation, candidate or informational source digest needs to resolve. It establishes document and structural consistency; it does **not** establish playback readiness, capability support or hardware qualification.

`PublishedTimingPin(song_id, revision_id, revision_digest)` is a local value validated for syntax (song identity as in the domain model, lowercase UUIDv4, lowercase SHA-256). It is not embedded in any portable document. It commits to the **revision document**, never to a profile digest alone; a pin that names a profile digest fails verification (`IDENTITY_MISMATCH`). Build persistence, activation and capability advertisement are T3.

## 9. Backup viability and the later work packages

T1 introduces **no** viability evaluator: the single authoritative evaluator of ADR 0043 section 11.9 belongs to T2 to T5 and must use actual pinned logical asset records and the full cue structure, not the T0 prototype's simplified workload. T1 supplies what it needs: exact canonical bytes and sizes, digests, the document relationships (profile named by revision) and the structure identity, and it keeps logical timing records, logical asset records, unique physical digests, serialised sizes and allocated sizes distinct (nothing here conflates them). Remaining responsibilities: **T2** enable_timing transition, catalog format 2, `timing` category, roots, bounds enforcement, admission; **T3** publication pins, readiness, `adaptive_timing` capability derivation; **T4** coverage, fingerprints, `export_identity`; **T5** archive format 2, viability evaluator, restore; **T6** retention view and reclamation review. Not started, not authorised.

## 10. Examples

The committed vectors in `tests/fixtures/timing/` are illustrations of sections 2 and 3 (a three-passage profile whose revision binds two cues of a synthetic song). They are generated from the production constructors; they are not a second specification.
