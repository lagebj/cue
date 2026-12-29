# ADR 0038: Admit bounded rhythmic reference observation and one shared musical clock as a deliberate, limited exception to the performance boundary

Status: Accepted (owner, 2026-12-27, PR 29 final review). Contract only: nothing is implemented, qualified or deployed, and acceptance authorises no stage use. Implementation follows the roadmap order and its prerequisites.

Proposal reference: P22 (spec §1.2, §6.4, §7.5). Specification: [creative-performance-appliance](../specs/creative-performance-appliance.md). Register: [V2-DECISIONS](../V2-DECISIONS.md).

Depends on: ADR 0016, ADR 0018

Dependency classes (spec §15.4). **Normative acceptance dependencies:** the line above only (both Accepted). **Coordinates with, not an acceptance dependency:** ADR 0039 (REHEARSAL, where the capability is also exercised), ADR 0041 (the layer classes and authored degradation that consume the timing states defined here; ADR 0041 depends on this ADR, never the reverse), ADR 0040 (what rehearsal may retain). **Implementation prerequisites (not an acceptance dependency):** the sample-frame scheduling contract of ADR 0019 and the workload-isolation contract of ADR 0025, both **Proposed and not accepted by this change**; they, or an owner-approved equivalent, must exist before any adaptive playback runs, and the minimum safeguards of spec §7.5.9 before any experimental adaptive playback on the OptiPlex. **Hardware integration prerequisites:** a qualified rhythmic reference input and a qualified capture and playback clock relationship (V6T1, I36). **Qualification prerequisites:** I34, I35, A122 to A124.

Owner decisions recorded (2026-12-27, PR 29 review): **O1** Performance may perform bounded, lightweight rhythmic reference analysis, musical clock tracking and approved tempo adaptation of existing musical material, as a narrowly defined exception: no generative AI, no composition, no instrument rendering or generation, no persistent learning, no timing profile modification, no unbounded analysis, no unqualified processing combinations; loss of timing evidence or capacity degrades gracefully without compromising playback and STOP. **O7** adaptive timing is declared supported in Performance only after the applicable decisions are Accepted, the timing waves are complete, real hardware is qualified, representative workload combinations are measured, STOP and playback stay protected under load, integrated rehearsal with the band is qualified and the owner approves the supported configuration; automated tests alone never suffice. **O8** Cue never invents a tempo or presents an unreliable estimate as established timing; an opening uses an approved prior, an explicitly authored provisional GO anchor or another approved fallback, otherwise timing-sensitive playback is withheld or degraded as authored; free-running layers and unrelated USB setlist playback stay unaffected.

Amends (effective on acceptance, 2026-12-27): the performance-boundary wording that forbids live tempo recognition and live adaptation against input in PERFORMANCE (spec §1.2 item 4, §6.4, SP-11, §14 deferred scope) and the rule of ADR 0024 that audio input and analysis are creative-only. ADR 0016, 0018 and 0024 keep their text and status. The prohibitions of the amended passages are replaced by exactly the exception below and nothing wider; every other prohibition stands.

## Decision scope

Contract: what a rhythmic reference is, what the appliance may do with it during PERFORMANCE and REHEARSAL, the shared musical clock abstraction, the timing states and the safety boundary around them. **Not decided:** the beat or tempo estimation method, any library, the time-stretching method, numerical limits (tempo range, correction rates, phase bounds, latency, CPU), the physical input channel and the feed composition. Those follow investigations I28 to I37 and their own technology ADRs.

## Context

BRØNN does not play to a click. Tempo varies between performances and inside songs. Fixed-timing playback is unsatisfactory for tempo-sensitive material (piano, trumpet, strings, melodic and rhythmic motifs). The owner direction of 2026-12-27 is that Cue follows the band, needs no click and no manual BPM, estimates pulse from a suitable audio input, adapts approved timing-sensitive material in a bounded way, and degrades safely, while performance reliability outranks adaptation quality.

The current contract forbids live tempo recognition, automatic alignment and live adaptation in PERFORMANCE for legitimate reasons: determinism, bounded resources, no creative or AI dependency in the playback path, and no silent behaviour change on stage. Conflicts C27 and C34 in `docs/specs/reconciliation.md`.

## Proposal

1. **A deliberate, limited exception, not a repeal.** PERFORMANCE and REHEARSAL may run exactly one bounded capability: lightweight rhythmic reference observation, estimation of pulse, tempo and beat phase, bounded adaptation of explicitly approved timing-sensitive layers, and deterministic fallback. Everything else the boundary forbids stays forbidden in PERFORMANCE: live generative composition, AI inference, live harmonic interpretation for creating music, instrument synthesis or creative rendering, autonomous cue triggering, automatic song navigation or unapproved section transitions, persistent learning, mutation of published content and unbounded background analysis.
2. **The physical sample clock stays the deterministic foundation.** The musical clock is an additional, bounded interpretation (spec §7.5.3) of nine distinct things that are never collapsed into one BPM value or one confidence indicator: the physical audio sample clock, monotonic elapsed time, estimated tempo, observed pulse, estimated beat phase, an authored musical anchor, a provisional GO-derived anchor, timing confidence (reported separately for tempo and for phase) and evidence freshness. **A learned tempo profile does not establish the current beat phase of the band.** The clock never replaces sample-frame scheduling.
3. **One shared clock.** Every timing-sensitive layer of a cue follows the same musical clock. No per-instrument estimator.
4. **Explicit rhythmic reference input.** A separately routed mono input selected by the operator, excluding Cue's own return, never passed through to an output, reported as present, clipping, insufficient or unreliable. Signal presence is not reliable musical timing. No complete drum multitrack is required.
5. **Volatile, scoped state.** The live timing state exists only for the current run, is bounded, is discarded at the end of the run, selection of another song, mode change or restart, and is never persisted by PERFORMANCE. REHEARSAL may contribute compact evidence under ADR 0040.
6. **Honest estimation.** The clock distinguishes steady tempo from precise beat alignment, reports half-time and double-time ambiguity, never assumes constant tempo or four-four time, never treats every transient as a beat, never treats the loudest instrument as the clock, and never claims position from tempo alone. Cue must not show false precision.
7. **Timing states** (logical states, not wire values): not required, acquiring, using timing prior, tracking, low confidence, reference lost, fallback active, recovering, not ready. Estimator changes never snap tempo or phase: adaptation is smooth and bounded by qualified limits (none invented here).
7a. **Anchors and phase (spec §7.5.10).** A beat-synchronised layer needs sufficiently reliable observed beat phase or an explicitly authored and approved provisional anchor strategy; a tempo estimate alone is never enough. A GO-derived anchor exists only where authored, is an operator-provided reference and not proof that the band is in phase, is represented as provisional, is replaced by measured evidence through bounded smooth correction, expires to the authored fallback if measured evidence does not arrive, and never causes an abrupt phase jump, uncontrolled catch-up playback or retroactive triggering of missed events.
7b. **Capture and playback clocks (spec §7.5.11).** Observations are timestamped on the capture stream and mapped to the playback sample timeline through a declared, qualified clock relationship that includes capture, processing and output latency and drift. A qualified full-duplex configuration with a known clock relationship is preferred; where a reliable phase relationship cannot be established, beat-synchronised operation is not claimed as supported and tempo-only adaptation may remain available when independently qualified.
8. **Opening cues.** No software can infer the current tempo before there is evidence, and Cue never aligns a first note retrospectively. Three situations are defined (spec §7.5.5): band already playing, cue starting with the band (an eligible timing prior: an approved profile, or in REHEARSAL only an explicitly selected eligible candidate, spec §7.5.5a; tempo only, never phase), cue starting before the band (explicitly approved opening strategy). With no eligible tempo source (neither reliable live evidence nor an eligible prior), a timing-sensitive opening is refused as not ready or follows an authored fallback; a layer that needs phase also needs measured phase or an authored provisional anchor strategy. No invented or fixed hard-coded BPM.
9. **Safe degradation is authored (the contract of ADR 0041 consumes these states) and never silent; the deterministic failure behaviour is the table of spec §7.5.12 and is decided per layer from its class, authored fallback and importance, never as one global fallback.** Loss of timing evidence activates only an approved fallback. Recovery of confidence never starts audio, triggers an omitted cue, advances a song or changes a layer's timing class, and returns to adaptation gradually and only where the authored contract allows.
10. **Resource protection outranks adaptation and is sequenced before experimental adaptive playback (spec §7.5.9, ROADMAP).** Playback and STOP responsiveness take precedence over observation, estimation and adaptation quality. Observation is suspendable or degradable without compromising essential playback; a resource metric never justifies an unapproved musical fallback. Workload classes and the measurable resource contract are in spec §7.5.9. Supported combinations of cues, layers and hardware are listed by qualification, not assumed. No GPU, no AI and no network in the timing path.
11. **No new operator burden.** No manual BPM entry, no tap tempo, no new mandatory pedal gesture. GO, STOP and navigation are unchanged.
12. **No new wire operations are introduced here.** The management-device operations this implies are semantic, validated and authoritative on Cue Core (ADR 0023), and are named only in the spec admission matrix as illustrative.

## Acceptance gates

- **Normative gate:** ADR 0016 and ADR 0018 Accepted (they are). Nothing else gates acceptance of this decision.

- **Contract gate (no hardware):** owner decision. The contract is testable with a simulated reference input, a deterministic timing trace and a simulated clock.
- **Technology gate:** estimator, tracker and time-stretching choices after I28, I29, I31, I32, I33 and I37 (software), each in its own technology ADR. Nothing is selected or installed here.
- **Qualification (separate, never a contract gate):** reference routing at the rehearsal rig and FOH (I36, A123), worst-case resource consumption on the OptiPlex (I35, A124), musical quality under varying tempo (I34), and playing with the band without a click (A122), all NOT RUN.

## Alternatives

- **Keep the prohibition total** (the fallback and the current behaviour): tempo-sensitive material is then limited to short operator-triggered phrases and free-running textures. This stays the behaviour of every cue that declares no timing-sensitive layer, and of every appliance without the capability.
- **Click track, manual BPM or tap tempo** (rejected by the owner for ordinary operation).
- **Pre-rendered alternatives at several tempos, selected by the estimate:** retained as a mixed-approach candidate in I32, not as a rejection of adaptive playback.
- **Live event-based synthesis following the band** (not implicitly approved; a future deterministic event-rendering alternative needs its own evaluation and ADR).

## Consequences

PERFORMANCE gains a bounded live input and one more thing that can be not ready. Playing without a reference remains fully supported. Every timing-dependent cue states its prerequisites, so an appliance without the input refuses or falls back as authored. Reproducibility changes meaning: identical approved assets remain byte-identical, and the live output is a deterministic function of the approved bytes, the approved profile, the authored parameters, the software version and the recorded timing evidence trace, which is what makes simulated timing input a faithful test.

## Validation

Simulated reference input and deterministic traces (steady, drifting, sparse, ambiguous, lost, clipped, recovered); state-machine tests for the timing states; STOP and playback independence under simulated overload; boundary tests that no prohibited capability is reachable from PERFORMANCE. Hardware evidence only through the qualification rows above.

## Acceptance record

Accepted by the owner on 2026-12-27 on the basis of decisions O1, O7 and O8 and the anchor, phase, clock-relationship, failure-behaviour and timing-source contracts above (spec §7.5.5a, §7.5.10 to §7.5.12). Normative dependencies: ADR 0016 and ADR 0018 (Accepted). Effects of acceptance: the performance-boundary amendment is the one exception of the Proposal and nothing wider; `AGENTS.md` records it; ADR 0019 and ADR 0025 stay Proposed and are implementation prerequisites; ADR 0024 stays Proposed and carries a consistency note only. Adaptive timing is **not** supported in PERFORMANCE by this acceptance: that needs the O7 gate (qualified hardware, measured workload combinations, band rehearsal without a click, and the owner approving the supported configuration).

## Explicitly not decided

Estimator, tracker and stretcher technology; libraries; numerical bounds; the reference channel and feed; the supported layer count; a persisted field or schema; any controller wire operation; whether any of this is Accepted.

## Owner decision recorded 2026-12-29 (PR 42 review)

**OD-V5T-6** (explicitly approved): The future musical timing tracker must supply sufficiently reliable musical-position (beat phase) evidence alongside tempo estimates; tempo alone is insufficient for beat-synchronised execution. This is a capability requirement, not a technology selection: no estimator, library or algorithm is approved by it. Changes no ADR status; no tracker is implemented or selected.
