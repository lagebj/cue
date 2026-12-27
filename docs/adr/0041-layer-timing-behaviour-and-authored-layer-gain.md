# ADR 0041: Define per-layer timing behaviour, authored degradation and per-layer gain as parts of the approved arrangement

Status: Proposed (V2; owner approval required). Nothing implemented.

Proposal reference: P24 (spec §7.5.7, §7.5.8, §7.6). Specification: [creative-performance-appliance](../specs/creative-performance-appliance.md). Register: [V2-DECISIONS](../V2-DECISIONS.md).

Depends on: ADR 0018, ADR 0019, ADR 0022, ADR 0024, ADR 0038

Clarifies (does not amend): ADR 0022 (attenuation-only loudness normalisation is one of three different gain concepts and is unchanged), ADR 0018 (a timing-driven fallback is not a layer failure; an unrecoverable essential timing loss is treated as the existing required-layer failure). Both stay Accepted.

## Decision scope

Contract: three logical timing behaviour classes, how they are recommended and overridden, the authored degradation contract, the adaptive playback operation on approved stems, per-layer gain and combined headroom. **Not decided:** the time-stretching algorithm or library, the stem representation, numerical gain bounds and amplification policy, numerical timing bounds.

## Context

Not all layers follow musical timing. A textured drone and a piano motif need different treatment; the same piano may be isolated atmosphere in one cue and a rhythmic motif in another. The existing creative architecture relies on pre-rendered approved audio. Per-layer gain exists as a creative parameter (spec §8.6.2) but has no stated relation to attenuation-only normalisation or to timing-induced peak changes. Conflicts C30 and C31.

## Proposal

**Timing behaviour (proposed logical names).**
- `FREE_RUNNING`: independent of the band's musical clock; uses the deterministic sample timeline; usable without any reference input.
- `PULSE_FOLLOWING`: responds to estimated pulse or tempo with bounded adaptation; exact beat phase not required for every event.
- `BEAT_SYNCHRONISED`: requires suitable tempo and beat-phase evidence; event placement follows the shared musical clock; stronger readiness and fallback requirements.

Timing behaviour is **not an intrinsic property of an instrument type**; it is chosen per layer for its musical role. Cue **recommends** a class from the layer's role; the operator can inspect and **override** it on the management device before approval; explicit operator intent outranks automatic inference. Timing behaviour belongs to the approved arrangement and cannot change silently, in particular not in PERFORMANCE.

**Authored degradation.** An arrangement containing a PULSE_FOLLOWING or BEAT_SYNCHRONISED layer carries an approved degradation strategy per such layer, chosen from: finish a short phrase safely, hold or sustain a prepared element, fade the affected layer, play explicitly authored free-running fallback material, refuse a new timing-dependent cue (readiness), stop the cue safely if an essential requirement cannot be met. Never silently: continue indefinitely at an incorrect fixed tempo, mute an essential required layer, substitute an unapproved arrangement, change a layer's timing class, trigger another cue or advance the song position. An activated fallback is the authored contract working, not a layer failure. If no authored strategy covers an essential loss, the cue stops safely with the authored bounded release and is treated as the existing required-layer failure of ADR 0018: it never counts as completion, re-arms the same cue and advances nothing. Recovery of timing confidence never starts audio or an omitted cue; return to adaptation is gradual and only where the authored contract allows.

**Adaptive playback of approved stems.** The original approved stem bytes remain immutable. A timing transformation is an explicitly approved playback operation, not regeneration or modification of the asset. It must preserve pitch, stereo relationships and authored gain; keep stable loop boundaries; keep acceptable attacks and articulation; avoid audible jumps; preserve STOP and release semantics; and stay within bounded latency and processing demand. The initial implementation direction stays pre-rendered approved audio; prepared independent layer stems, source-relative timing metadata, beat-relative anchors, bounded pitch-preserving time stretching, timing-sensitive segments, pre-rendered alternatives and a mixed approach (only selected stems adaptive) are investigated (I32, I33, I34). A future deterministic event-based renderer is not implicitly approved.

**Per-layer gain.** Logical per-layer parameter in dB, bounded, adjustable independently for each enabled layer, with stable layer identity and non-destructive editing. Three gain concepts are distinct and never merged: (1) attenuation-only loudness normalisation (ADR 0022, unchanged); (2) **authored layer balance**, a stored part of the arrangement; (3) **temporary audition monitoring level** with audition-only mute and solo, never stored. A gain-only change needs only a mix rebuild (spec §8.6.3 class 1) and never regenerates unchanged stems. Approval pins the effective gains into the published performance revision (immutable); there is no operator-facing change to an active published arrangement in PERFORMANCE and no uncontrolled live automatic gain. Layer gain is not permission for unrestricted amplification: any gain policy permitting amplification beyond the attenuation-only guarantees needs explicit bounds, validation and a separate owner approval (open question O6; this ADR proposes none). **Combined bus headroom and peak validation** include worst-case loop overlap, release tails and the peak changes timing adaptation can cause; they are findings, not automatic gain changes (SP-30).

## Acceptance gates

- **Contract gate (no hardware):** owner decision.
- **Technology gate:** time-stretching and stem representation after I32 and I33; numerical bounds after measurement.
- **Qualification (separate, never a contract gate):** listening to adaptive piano, trumpet, strings, synths and rhythmic atmospheres at varying tempo (I34), headroom with adaptation on the rig and FOH (A124).

## Alternatives

- **Timing class as an instrument property.** Rejected: the owner's piano example shows the same instrument needs different classes.
- **Automatic fallback to whatever sounds best.** Rejected: unapproved musical behaviour.
- **Folding gain into normalisation.** Rejected: ADR 0022 is attenuation-only and opt-in; authored balance is a creative decision.

## Consequences

The arrangement gains two authored attributes per layer and a degradation contract; the editor and readiness checks must present them simply. Existing arrangements without timing attributes are FREE_RUNNING.

## Validation

Fixture tests: classes recommended and overridden, class immutable in PERFORMANCE, every timing-sensitive layer has an approved strategy, gain-only change keeps stem digests, pinned gains immutable, combined headroom validated including simulated adaptation extremes, fallback never silent, recovery never starts audio.

## Explicitly not decided

Time-stretch method; stem or segment representation; numerical gain, amplification and timing bounds; ZenPad layout; wire operations.
