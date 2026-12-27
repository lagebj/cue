# ADR 0040: Separate musical material, learned timing profiles and live timing state, and bind approved timing profile revisions to immutable performance revisions

Status: Accepted (owner, 2026-12-27, PR 29 final review). Contract only: nothing is implemented, qualified or deployed, and acceptance authorises no stage use. Implementation follows the roadmap order and its prerequisites.

Proposal reference: P23 (spec §8.12, §11.6). Specification: [creative-performance-appliance](../specs/creative-performance-appliance.md). Register: [V2-DECISIONS](../V2-DECISIONS.md).

Depends on: ADR 0017, ADR 0020, ADR 0031, ADR 0036, ADR 0037

Dependency classes (spec §15.4). **Normative acceptance dependencies:** the line above, all Accepted, and all storage and persistence decisions. This ADR deliberately names **no** timing, playback, routing or mode ADR, so neither its acceptance nor the acceptance of ADR 0038, 0039 or 0041 gates V4.3 (ROADMAP "V4.3 independence"). **Coordinates with, not an acceptance dependency:** ADR 0038 (the timing the evidence describes), ADR 0039 (the mode in which learning, trial and approval take place), ADR 0041 (layer timing behaviour pinned alongside). **Implementation prerequisites:** for the sub-wave V4T (not V4.3), a separate persisted timing format decision before any timing profile data is stored (below); the timing sub-waves V6T3b for real learning. **Hardware integration prerequisites:** none. **Qualification prerequisites:** I34, A46 (restore on a clean instance), A117.

**V4.3 independence.** V4.3 needs no part of this ADR to be Accepted: it may test the storage contract with representative fixtures of **reserved timing capability data** (opaque, versioned, unknown-capable) and must handle unknown or unsupported capability data explicitly (preserve it, report it, never discard it silently, never interpret it). V4.3 requires no musical clock, estimator, live reference capture, adaptive stem playback or unrelated Proposed ADR.

Owner decisions recorded (2026-12-27, PR 29 review): **O4** the operator may review, test and explicitly approve a candidate profile in an appropriate CREATIVE or REHEARSAL workflow **while playback is stopped**; approval never silently modifies an active or previously published performance revision, and publishing with a new profile produces a new immutable revision through the established workflow. **O5** the logical persistence, backup, restoration, compatibility and retention contracts are resolved here; unrelated V4.3 work is not made dependent on the adaptive-timing architecture; reserved capability fixtures and forward-compatible storage contracts may be used; **a concrete timing persistence format must be decided and reviewed before any timing data is persisted**. **O3** is recorded in ADR 0039.

Extends (does not amend): ADR 0017 (the domain model gains a logical timing profile entity), ADR 0020 (retention and protection), ADR 0031 and ADR 0037 (what the two backup profiles preserve), ADR 0036 (persistence format). Those ADRs are Accepted and keep their text. The logical requirements below do not choose a schema, a file or a format change.

## Decision scope

Contract: the three kinds of timing information and their separation, how learning is bounded, who approves, how an approved profile reaches a performance without copying assets, how timing knowledge survives publication, backup and restoration, and how it is retained. **Not decided:** persisted fields, files, a format migration, the learning algorithm, numerical retention bounds.

## Context

Progressive rehearsal learning must improve timing knowledge over repeated rehearsals without silently rewriting approved material, without making PERFORMANCE mutable, without regenerating unchanged audio and without making a performance backup depend on learning recordings. Conflicts C29 and C33.

## Proposal

1. **Three separate things.** *Musical material* (approved generated audio, arrangements, stems, authored gain and playback behaviour; immutable once approved). *Learned timing profile* (versioned evidence and interpretation of how the band typically plays a song or passage). *Current live timing state* (volatile observation for the current run). Nothing in the third flows into the first or second except through the learning and approval rules below.
2. **A timing profile may retain** (logical, not a schema): song identity; cue or passage identity where relevant; opening pulse and tempo estimate; typical tempo ranges; variation between rehearsals; subdivision interpretations; timing transition observations; confidence; number and quality of observations; provenance and revision information; known uncertainty and unsupported situations.
3. **Learning rules** (a run never needs successful timing-sensitive playback; a reference-only run is sufficient). Learn progressively from repeated rehearsals; one anomalous rehearsal never overwrites established knowledge; unreliable input is rejected or down-weighted; uncertain or contradictory observations are treated conservatively; song-level and passage-level timing are separate; no song is assumed to have one fixed tempo; previous approved profiles are retained; retained observations are bounded; the band is never recorded continuously for timing; compact timing evidence is retained instead of raw audio by default.
4. **Authority.** Only the operator promotes a candidate to an approved profile revision. Rehearsal observation never alters an approved profile or the timing configuration of an approved performance. Placement (owner decision O4): *trial* a candidate in REHEARSAL (volatile selection for a run), *approve* and *return to an earlier approved revision* in REHEARSAL or CREATIVE while idle (playback stopped) against a fresh revision, *reset learned timing* as an explicit MANAGEMENT maintenance action with confirmation.
4a. **Four kinds of timing information are never conflated (spec §8.12.8):** a *transient estimate* of the current run (volatile); an *unapproved candidate* (working data, may be selected for evaluation in REHEARSAL, never in PERFORMANCE); an *approved profile revision* (immutable); and an *approved revision pinned to a published performance revision* (immutable reference by identity and digest). An unapproved candidate is never silently promoted into PERFORMANCE, and selecting a candidate for evaluation bypasses neither the minimum timing confidence requirements nor the adaptive playback safety constraints. **A selected, eligible candidate may serve as a temporary timing prior in REHEARSAL only** (spec §7.5.5a: same song or passage, explicit selection, known revision and provenance, eligible under the same confidence, freshness and safety requirements, permitted opening strategy); it supplies tempo and never beat phase, applies to the selected evaluation run only and is cleared when the evaluation ends or REHEARSAL is left. In PERFORMANCE only the approved profile pinned to the published revision may serve as a prior.
4b. **Observation lifecycle (spec §8.12.7).** A run starts only when explicitly initiated, ends when the operator stops it, retains only compact observations attributed to the selected song and passage, discards everything of a cancelled run, contributes to a candidate through the conservative learning rules of 3, and never keeps raw rehearsal audio as an implicit consequence of timing analysis.
5. **Approved profile revisions are immutable.** A new approved revision never edits an earlier one; earlier approved revisions stay retained and selectable.
6. **Reaching a performance.** A performance build pins the approved timing profile revision it uses, by identity and content digest, in the same way it pins effective gains (ADR 0022, ADR 0036). Approving a new profile revision does not touch the arrangement, the stems or their digests: the operator publishes a **new immutable performance revision** that references the new profile revision and the unchanged assets by identity. Because assets are content-addressed (ADR 0036) the bytes are stored once; nothing is copied or regenerated. Activation remains the separate idle-only selection of ADR 0036.
7. **Retention roots.** Approved profile revisions referenced by any retained or published performance revision, the active and previous builds and pending transactions are retention roots; candidate profiles and bounded observation sets are operator-visible working data with explicit bounds; housekeeping never silently removes timing knowledge; there is no automatic deletion of approved musical material or approved profiles. Retention is understandable per song and per profile. The 85 % and 95 % storage health thresholds and the authoritative reserve are unchanged (ADR 0020).
8. **Backup profiles (ADR 0031, ADR 0037).** *Full project backup* preserves editable and approved material, retained timing evidence, candidate and approved profiles, layer timing behaviour, provenance and authored gains. *Performance backup* preserves everything needed to play: approved assets and arrangements, **effective** gains, the approved profile revisions the performance needs, the timing behaviour and fallback contracts, the **declared rhythmic reference capability requirement** and the output and device capability requirements. It never requires original learning recordings, an estimator's training data or a creative engine. A restored performance whose declared requirement the target lacks (no qualified reference input, an unqualified combination) **exposes the missing capability and refuses or follows the authored fallback**; it never silently substitutes different behaviour. Free-running playback of such a cue is available only if the authored contract allows it.
9. **Format compatibility.** Persistence format 1 is not changed by this ADR. Real timing data becoming persistent is a schema-evolution decision that needs its own compatibility analysis (format number, reader behaviour for older releases, archive manifest version, restore of every earlier version per ADR 0037) and an owner decision before **V4T** or any actual timing profile data is persisted by a real feature. **V4.3 needs no such decision**: it may start and complete without a concrete timing persistence schema, tests the storage, backup and restore contract with representative fixtures or explicitly reserved future capability contracts, and handles unknown capability data explicitly. No schema is selected here, and no actual timing profile data is persisted before the format is decided and reviewed.
10. **Bounded learning storage and no continuous recording.** Observation is accumulated only when REHEARSAL is running a timing-relevant song with a reliable reference; the amount retained per song and in total is bounded by configured limits to be set by measurement; excess is condensed or refused, never grown silently.

## Acceptance gates

- **Normative gate:** the Accepted storage and persistence ADRs only. V4.3 does not wait for this ADR.

- **Contract gate (no hardware):** owner decision. Testable with fixture profiles, simulated observation sets and the existing store tests.
- **Technology gate:** schema and format evolution (a separate decision required by V4T, never by V4.3, before real timing data persists); learning method after I30.
- **Qualification (separate, never a contract gate):** clean-instance restore of a timing-dependent performance on an appliance lacking the reference input (A46 extends, A117), real rehearsal accumulation over several sessions (I34).

## Alternatives

- **Learn directly into the approved arrangement.** Rejected: silent mutation of approved material.
- **Store raw rehearsal recordings and re-analyse.** Rejected as the default: storage cost, privacy, continuous-recording concern; compact evidence is retained, and raw audio only if the operator explicitly retains a capture.
- **Copy the arrangement and assets for every timing change.** Rejected: duplicates bytes, contradicts ADR 0036.

## Consequences

One more retained entity with its own retention and backup meaning, and a deliberate schema decision before persistence. Operators who never learn timing see nothing.

## Validation

Fixture tests: candidate never replaces approved without approval; anomalous observation sets rejected or down-weighted; approval creates a new revision and a new performance revision with unchanged asset digests and no copied bytes; rollback returns to the earlier revision; housekeeping and storage pressure never remove referenced profiles; performance backup restores with the declared capability requirement visible; full backup preserves evidence.

## Acceptance record

Accepted by the owner on 2026-12-27 on the basis of decisions O4 and O5 and the observation lifecycle, four-kinds distinction and candidate-prior rule above. Normative dependencies: ADR 0017, 0020, 0031, 0036 and 0037 (Accepted). It gates nothing in V4.3: V4.3 may start and complete with no timing persistence schema; real timing profile storage is V4T, after a separately decided and reviewed persistence format. Acceptance selects no schema and persists nothing; persistence format 1 is unchanged.

## Explicitly not decided

Persisted fields and files, serialisation, format number, learning algorithm and weighting, retention numbers, which timing fields are first persisted.
