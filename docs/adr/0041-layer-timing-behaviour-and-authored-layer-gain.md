# ADR 0041: Define per-layer timing behaviour, authored degradation and per-layer gain as parts of the approved arrangement

Status: Accepted (owner, 2026-12-27, PR 29 final review). Contract only: nothing is implemented, qualified or deployed, and acceptance authorises no stage use. Implementation follows the roadmap order and its prerequisites.

Proposal reference: P24 (spec §7.5.7, §7.5.8, §7.6). Specification: [creative-performance-appliance](../specs/creative-performance-appliance.md). Register: [V2-DECISIONS](../V2-DECISIONS.md).

Depends on: ADR 0018, ADR 0022, ADR 0038

Dependency classes (spec §15.4). **Normative acceptance dependencies:** the line above. ADR 0018 and ADR 0022 are Accepted; ADR 0038 (Accepted first) does **not** depend on this ADR (the previous mutual dependency was removed: ADR 0038 defines the clock and timing states, this ADR defines the layer classes and authored behaviour that consume them). **Coordinates with, not an acceptance dependency:** ADR 0040 (pinning of approved profiles in a performance revision), ADR 0039. **Implementation prerequisites:** ADR 0019 (scheduler, Proposed) and ADR 0024 (creative arrangement, Proposed); neither is accepted by this change. **Hardware integration prerequisites:** none for the contract. **Qualification prerequisites:** I34, A124.

Owner decision recorded (2026-12-27, PR 29 review): **O6** per-layer gain is **attenuation-only**: the operator may reduce a layer's gain, raise a previously attenuated layer back toward unity and mute or disable a layer through the arrangement workflow; the operator may **not** amplify a layer beyond its original rendered level through this control; no hidden makeup gain and no automatic amplification; instrument layer gain, cue-level gain, loudness normalisation, output bus gain and external interface or FOH gain stay distinct.

Clarifies (does not amend): ADR 0022 (attenuation-only loudness normalisation is one of three different gain concepts and is unchanged), ADR 0018 (a timing-driven fallback is not a layer failure; an unrecoverable essential timing loss is treated as the existing required-layer failure). Both stay Accepted.

## Decision scope

Contract: three logical timing behaviour classes, how they are recommended and overridden, the authored degradation contract, the adaptive playback operation on approved stems, per-layer gain and combined headroom. **Not decided:** the time-stretching algorithm or library, the stem representation, numerical gain bounds and amplification policy, numerical timing bounds.

## Context

Not all layers follow musical timing. A textured drone and a piano motif need different treatment; the same piano may be isolated atmosphere in one cue and a rhythmic motif in another. The existing creative architecture relies on pre-rendered approved audio. Per-layer gain exists as a creative parameter (spec §8.6.2) but has no stated relation to attenuation-only normalisation or to timing-induced peak changes. Conflicts C30 and C31.

## Proposal

**Timing behaviour (logical names).**
- `FREE_RUNNING`: independent of the band's musical clock; uses the deterministic sample timeline; usable without any reference input.
- `PULSE_FOLLOWING`: responds to estimated pulse or tempo with bounded adaptation; exact beat phase not required for every event.
- `BEAT_SYNCHRONISED`: requires suitable tempo and beat-phase evidence; event placement follows the shared musical clock; stronger readiness and fallback requirements.

Timing behaviour is **not an intrinsic property of an instrument type**; it is chosen per layer for its musical role. Cue **recommends** a class from the layer's role; the operator can inspect and **override** it on the management device before approval; explicit operator intent outranks automatic inference. Timing behaviour belongs to the approved arrangement and cannot change silently, in particular not in PERFORMANCE.

**Authored degradation.** An arrangement containing a PULSE_FOLLOWING or BEAT_SYNCHRONISED layer carries an approved degradation strategy per such layer, chosen from: finish a short phrase safely, hold or sustain a prepared element, fade the affected layer, play explicitly authored free-running fallback material, refuse a new timing-dependent cue (readiness), stop the cue safely if an essential requirement cannot be met. Never silently: continue indefinitely at an incorrect fixed tempo, mute an essential required layer, substitute an unapproved arrangement, change a layer's timing class, trigger another cue or advance the song position. An activated fallback is the authored contract working, not a layer failure. If no authored strategy covers an essential loss, the cue stops safely with the authored bounded release and is treated as the existing required-layer failure of ADR 0018: it never counts as completion, re-arms the same cue and advances nothing. Recovery of timing confidence never starts audio or an omitted cue; return to adaptation is gradual and only where the authored contract allows.

**Adaptive playback of approved stems.** The original approved stem bytes remain immutable. A timing transformation is an explicitly approved playback operation, not regeneration or modification of the asset. It must preserve pitch, stereo relationships and authored gain; keep stable loop boundaries; keep acceptable attacks and articulation; avoid audible jumps; preserve STOP and release semantics; and stay within bounded latency and processing demand. The initial implementation direction stays pre-rendered approved audio; prepared independent layer stems, source-relative timing metadata, beat-relative anchors, bounded pitch-preserving time stretching, timing-sensitive segments, pre-rendered alternatives and a mixed approach (only selected stems adaptive) are investigated (I32, I33, I34). A future deterministic event-based renderer is not implicitly approved.

**Per-layer gain.** Logical per-layer parameter in dB, bounded, adjustable independently for each enabled layer, with stable layer identity and non-destructive editing. Three gain concepts are distinct and never merged: (1) attenuation-only loudness normalisation (ADR 0022, unchanged); the further levels (cue-level gain, output bus gain, external interface and FOH gain) are also separate; (2) **authored layer balance**, a stored part of the arrangement; (3) **temporary audition monitoring level** with audition-only mute and solo, never stored. A gain-only change needs only a mix rebuild (spec §8.6.3 class 1) and never regenerates unchanged stems. Approval pins the effective gains into the published performance revision (immutable); there is no operator-facing change to an active published arrangement in PERFORMANCE and no uncontrolled live automatic gain. Layer gain is **attenuation-only (owner decision O6)**: its range ends at the layer's original rendered level (unity); an operator can reduce it, restore an attenuated layer toward unity, and mute or disable the layer, and can never amplify beyond it through this control; no hidden makeup gain and no automatic amplification exist. The lower bound is a measured, qualified value (none invented here). A request above unity is refused (`GAIN_OUT_OF_BOUNDS`). **Combined bus headroom and peak validation** include worst-case loop overlap, release tails and the peak changes timing adaptation can cause; they are findings, not automatic gain changes (SP-30).

## Timing behaviour and phase (contract refinements)

- A learned tempo does not establish beat phase (ADR 0038, spec §7.5.10). Opening by class: **FREE_RUNNING** may begin without any reliable musical clock and is never needlessly stretched or resynchronised; **PULSE_FOLLOWING** needs an eligible tempo source (a reliable live estimate or an eligible timing prior, spec §7.5.5a) and may begin where its authored opening and fallback contract permits, adapting gradually as reliable observations arrive; **BEAT_SYNCHRONISED** needs **both** an eligible tempo source **and** sufficiently reliable measured beat phase or an explicitly authored and approved provisional anchor strategy (a GO-derived provisional anchor, a bounded start window or another approved opening). A tempo source alone is insufficient, and a GO anchor alone (which establishes a provisional position and never a tempo) is insufficient; otherwise the layer is refused (not ready) or follows its authored fallback according to its importance.
- Each timing-sensitive layer carries an importance (essential or optional, as ADR 0018 required layers) and its approved fallback; the failure table of spec §7.5.12 resolves every timing failure per layer from its class, fallback and importance. No global fallback is applied to the whole arrangement.

## Acceptance gates

- **Contract gate (no hardware):** owner decision (O6 recorded as approved).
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

## Acceptance record

Accepted by the owner on 2026-12-27, after ADR 0038 (its normative dependency, with ADR 0018 and ADR 0022), on the basis of decision O6 and the class, readiness, anchor and fallback refinements above. ADR 0019 and ADR 0024 stay Proposed and are implementation prerequisites. Gain is attenuation-only; no amplification exists.

## Explicitly not decided

Time-stretch method; stem or segment representation; numerical gain lower bound and timing bounds (amplification is not permitted by O6); ZenPad layout; wire operations.

## Owner decisions recorded 2026-12-29 (PR 42 review)

Explicitly approved by the owner; they refine this contract and change no ADR status. **OD-V5T-1** optional-layer fallback coverage: Every optional timing-sensitive layer has complete authored fallback coverage for every applicable timing failure situation. Optional does not mean that arbitrary omission, muting or substitution is permitted. **OD-V5T-2** missed musical events: A missed musical event is never played retrospectively or triggered at an arbitrary later position: the authorised fallback applies, or the cue fails when an essential requirement cannot be satisfied. **OD-V5T-3** beat-synchronised re-entry: Beat-synchronised re-entry is permitted only at explicitly authored future entry points and only on sufficiently reliable timing evidence; unsupported return strategies are refused. No additional re-entry capability is required in V5T. **OD-V5T-4** fixed-duration adaptive loops: Fixed-frame-duration adaptive loops remain unsupported and are refused at admission until their implementation and qualification are explicitly addressed. **OD-V5T-5** shared musical anchor: A cue has ONE shared provisional musical anchor position. Individual layers keep independent authorisation, expiry, disagreement tolerance and fallback policy. **OD-V5T-7** optional-layer execution failure: An optional-layer execution failure does not automatically terminate the whole cue. Unaffected layers continue where the affected layer has an authorised degradation strategy, safe isolation of that layer is established, continued execution stays within admitted resource bounds and the required silence or termination acknowledgements are known. Where execution safety or silence cannot be established the existing controlled cue failure and termination contract applies. PR 41 safety guarantees are not weakened and no new production executor capability is introduced in V5T for this. Status of implementation: see [V2-DECISIONS](../V2-DECISIONS.md); OD-V5T-7 is accepted but NOT implemented (executor wave).
