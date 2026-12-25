# ADR 0024: Define bounded capture, offline analysis, manual recipes and deterministic offline generation without AI

Status: Proposed (V2; owner approval required). Nothing implemented.

Proposal reference: P06 (spec §8). Specification: [creative-performance-appliance](../specs/creative-performance-appliance.md). Register: [V2-DECISIONS](../V2-DECISIONS.md).

Depends on: ADR 0016

## Decision scope

Contract: capture, offline analysis, manual recipe creation and deterministic offline generation, all in CREATIVE and independent of any AI model. The optional AI interpreter is ADR 0027. Synthesis engine and analysis library are not chosen.

## Context

The specification adds audio capture, note analysis and generation. None exists. AGENTS.md keeps audio processing external for V1. Conflict C09.

## Proposal

- Capture occurs only in CREATIVE, from the selected input, bounded by time and bytes, with no pass-through; capture-first is the initial path. Live experimentation stays optional and experimental.
- Offline analysis yields confidence-labelled events from a capture or an existing asset; uncertain events are flagged or discarded, never invented.
- A **manual recipe** is a validated, versioned structure the operator can create and edit with no AI; generation from a recipe is offline and reproducible from recorded seed and engine versions, and its approved bytes are what performance plays.
- PERFORMANCE has no dependency on capture hardware, analysis or generation.
- **Sound sources (refinement of 2026-12-25).** A recipe addresses sampled instruments (ADR 0033), synthesisers, sample-based textures, processed captured audio, hybrids and non-tonal sources through one instrument-definition concept and the declared capabilities of each.
- **Non-destructive layer model.** A generated atmosphere is an editable arrangement of independent **musical layers**. Terms, aligned with the domain model (ADR 0017) and not competing with it: *instrument definition* (the available sound source), *musical layer* (the instrument's authored or generated contribution and behaviour; the creative-side counterpart of the playback layer a cue schedules), *recipe* (versioned creative instructions), *rendered stem* (immutable audio of one generated layer), *composite cue* (the cue one GO triggers) and *published performance build* (immutable). Layer identity is stable across compatible edits; several layers may share an instrument with different roles, settings, timing and processing.
- **Draft operations, CREATIVE only:** add, enable, disable, re-enable, remove from the draft, duplicate where permitted, replace the instrument, adjust gain, effects and placement, inspect and audition one layer or the combination, lock and unlock, regenerate one layer, request an alternative interpretation, compare retained candidates and revert. Disabling never deletes recipe, stem or associated material; removing a layer reference and deleting its asset are separate operations; approved and published arrangements stay immutable, and editing one creates a draft.
- **Selective regeneration.** Unchanged layers reuse their original stem **bytes** (rerunning a recipe is not reuse). Changes are classified as: mix-only rebuild; reprocessing of an existing stem; generation of a new performance; invalidation of dependent processing. Rebuilding shared effects or revalidating composite safety is legitimate and never regenerates unrelated musical performances. Layer-level provenance, parameters and randomness boundaries keep one layer's edit from altering another. Whether performance uses separate stems or another prepared representation is left to the playback contract (ADR 0019); the mechanism is deferred (I21). A cancelled or failed render leaves the previous usable draft intact.
- **Locking.** A locked layer's musical performance survives later manual and AI-assisted generation until the operator unlocks or explicitly replaces it.
- **Musical context.** Detected pitch, harmonic interpretation, musical context and creative intent are distinct (spec §8.7). A detected C is not C major and a C/G dyad is neither major nor minor; Cue never silently imposes a scale, quantises or corrects material into a guessed scale, and does not present inferred information as fact below sufficient confidence. A **song-level musical profile** (all parts optional) supplies defaults; cues, captured passages and layers may override it, and it never forces one tonality on the whole song. **Explicit operator constraints outrank automatic inference**, applied per field in the order layer, cue or passage, song, inferred context (by specificity, then confidence), none; inferred values stay advice with source and confidence; incompatible combinations are shown and same-level explicit conflicts refuse generation until the operator chooses (spec §8.7.3). **A context change never alters locked stems**: it flags layers whose rendering context differs, marks unlocked dependents stale without regenerating them, leaves approved and published material immutable and regenerates only the layers the operator selects, for AI-assisted operations as for manual ones (spec §8.7.8). A bounded set of **harmonic strategies** (direct note following, octave following, tonal anchoring, selected interval following, explicit scale-constrained generation, observed pitch collection, controlled dissonance, non-tonal generation) is developed incrementally; observed pitch collections and constrained note following are the preferred initial strategies where no tonal context is established. Controlled dissonance needs explicit intent and bounds. Silence is a valid output when no sufficiently confident contribution exists. Generation must be manual-capable without AI, and PERFORMANCE never analyses or interprets music.
- **One layer model for sampled and synthesised sources (2026-12-25).** Synthesiser voices and sampled instruments are both sound sources (an instrument definition or a synthesis profile) in the same layer model, with the same operations, locking and selective regeneration. A synthesised layer's record includes engine version, profile and preset identity, resolved parameters, asset references with digests, musical context and random seed; exact reproduction relies on the approved stem bytes. A different engine, mapping or preset version yields a new candidate and never replaces an approved or published stem; the versioning chain is in spec §8.8.9 and ADR 0033. Synthesis evolution is bounded in range and rate and constrained by restraint limits (spec §8.8.4). An engine crash or hang ends only its render job.
- **Creative sessions (refinement of 2026-12-25, spec §8.10).** A *Creative Session* scoped to a song or provisional song draft holds planned *cue slots* (authoring targets, never playable by themselves), captures, takes, jobs and candidate references; it is interruptible, bounded by ADR 0020 and neither approved nor published. Capture is by GO and STOP: planned (armed slot; STOP may arm the next slot only in an explicitly selected sequential workflow and never starts anything; no wrap, no automatic cue creation) or exploratory (deterministic temporary labels over stable identities, no name, instrument, intent, scale or recipe required). Takes are never replaced silently; repeating a capture, regenerating an arrangement, selectively regenerating a layer and rebuilding the mix are distinct. Intent inherits song, cue, layer under the precedence of §8.7.3 and never edits rendered audio silently. Rendering is **immediate** or **deferred** (explicit, visible; deferred proposed as the multi-cue default); a capture without sufficient intent stays pending. Jobs: one foreground capture or audition, initially one heavyweight job, bounded queues, no start that would disturb a capture or violate admission or use stale sources; STOP is contextual and never cancels the queue; failures keep source captures; nothing plays when rendering ends. Completion publishes or activates nothing; capture order is not performance order. **Domain conflict to settle:** ADR 0017 (Accepted) groups songs in MANAGEMENT; a provisional draft created in CREATIVE is treated as authoring state outside the library until completed in MANAGEMENT, and whether to clarify ADR 0017 is an owner decision (reconciliation C20). ADR 0016, 0017 and 0018 are not edited.
- **Persistent review and audition (spec §8.11).** Retained material (captures, candidates, layers, approved and published cues) can be browsed and auditioned in CREATIVE independently of a session, input, import stick, AI or engine when rendered audio is retained; playing creates no revision; audition-only solo and mute change no stored state; direct listening and authored preview are distinct; audition never changes the performance selection and is refused during PERFORMANCE playback; listening never approves or promotes.
- **Not in PERFORMANCE.** Layer selection, editing, regeneration and instrument substitution are refused in PERFORMANCE; no pedal combination is added for editing.

## Acceptance gates

- **Contract gate (no hardware):** Owner decision; I06 (software, on fixtures) on analysis quality; I26 (software, session state, bounded queues, limits and interruption recovery on fixtures and a fake worker).
- **Technology gate:** Synthesis engine, analysis library and plugin hosting each need their own later ADR.
- **Qualification (separate, never a contract gate):** Capture from isolated rehearsal sends and musical acceptance (A15, A16); a multi-passage rehearsal session and audition on the OptiPlex and rig (I27, A30, A93, A99); OptiPlex cost measurements (I07).

## Alternatives

- Make AI the only way to create recipes (rejected: AI-07, manual workflow must stand alone)

## Consequences

Captures, renders and independently retained stems compete for the SSD budget (ADR 0020); factory instruments have their own (ADR 0033).

## Validation

Fixture-based tests of session progression, deferred rendering, bounded jobs, recovery and review with fake workers and fake input (A86 to A99, I26); fixture-based tests of recipe validation, deterministic rendering and refusal in PERFORMANCE (A15-A17); stem-byte reuse, locking, revert and failure behaviour with a fake renderer (A62 to A66); musical-context behaviour on fixtures (A69 to A71, I22).

## Explicitly not decided

Synthesis engine, sampler, analysis library, plugin hosting, the mechanism that realises stem reuse, and the persistence form of layers, recipes and musical profiles.
