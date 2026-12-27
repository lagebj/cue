# ADR 0039: Add a distinct REHEARSAL mode to the appliance mode contract

Status: Accepted (owner, 2026-12-27, PR 29 final review). Contract only: nothing is implemented, qualified or deployed, and acceptance authorises no stage use. Implementation follows the roadmap order and its prerequisites.

Proposal reference: P21 (spec §4, §4.2, §10.4). Specification: [creative-performance-appliance](../specs/creative-performance-appliance.md). Register: [V2-DECISIONS](../V2-DECISIONS.md).

Depends on: ADR 0016

Dependency classes (ADR dependency graph, spec §15.4): the line above is the only **normative acceptance dependency**. Coordinates with, not an acceptance dependency: ADR 0038 (the timing the mode exercises), ADR 0040 (what the mode may commit, and approval). Implementation prerequisites: the simulated rehearsal of V5 (ADR 0019 scheduler contract, Proposed, is a V5 prerequisite and not a condition of this decision). Hardware integration prerequisites: none for the contract. Qualification prerequisites: real-pedal edge behaviour (A25) and the band in rehearsal (A122).

Owner decisions recorded (2026-12-27, PR 29 review): **O2** REHEARSAL is a distinct mode between CREATIVE and PERFORMANCE and must not become another creative mode or an unrestricted PERFORMANCE; **O3** an approved but unpublished arrangement may be temporarily selected for rehearsal, explicitly, validated and isolated from the active performance configuration (below); **O4** (placement of profile approval) is recorded in ADR 0040.

Amends (effective on acceptance, 2026-12-27): the mode set of ADR 0016 and the sentence of its owner decision that PERFORMANCE serves practice and live shows. ADR 0016 stays Accepted and unrewritten; it carries a one-line pointer to this ADR. The mode mechanism (epoch, idle-only transitions, quiescence) is reused unchanged.

## Decision scope

Contract: one additional operating mode and the admission of operations in it. No implementation, no new controller wire operation, no persisted field.

## Context

Today PERFORMANCE means "concert and rehearsal playback". The owner direction of 2026-12-27 needs a place where the band plays with Cue, the same engine as PERFORMANCE is exercised, timing evidence may be collected and candidate timing profiles may be trialled, without turning PERFORMANCE into a learning mode and without making rehearsal a creative-generation mode. Conflict C28.

## Proposal

- Modes: **PERFORMANCE** (published and selected performance material, approved timing profile, bounded adaptation, simple GO, STOP and navigation; no persistent learning, no profile change, no generation, no unapproved arrangement change), **REHEARSAL** (playing approved or explicitly selected rehearsal material with the band through the same playback and timing engine intended for PERFORMANCE; observing timing; collecting bounded evidence; evaluating layer timing behaviour; trialling candidate timing profiles; repeating songs and passages; **not** a creative-generation mode), **CREATIVE** and **MANAGEMENT** as accepted.
- "Rehearsal material" means approved arrangement revisions, selected explicitly; unapproved draft audio is auditioned in CREATIVE only. Owner decision O3 (approved): an approved but unpublished revision may be rehearsed through the **temporary rehearsal selection** below; an unapproved draft never may.
- **Lifecycle (unchanged mechanism).** Cold boot is silent and PERFORMANCE. Mode changes are explicit and idle-only, increment the control epoch, clear pending mode-specific commands and require fresh button edges. A mode change never starts playback, recording, generation or estimation-driven audio. REHEARSAL adds no mandatory pedal combination. Display disconnection never triggers playback or changes mode. Existing V1 operation is unchanged and is PERFORMANCE.
- **Admission** is the single authoritative matrix of spec §10.4, extended with REHEARSAL rows; spec §4.2 only summarises by class.
- Entering REHEARSAL or PERFORMANCE requires creative jobs cancelled and joined, as for PERFORMANCE today. Entering CREATIVE or MANAGEMENT requires all audio ended.
- **Learning is a REHEARSAL privilege** (ADR 0040): evidence accumulates in bounded volatile memory during a run and is committed only while idle through the shared storage admission. PERFORMANCE persists nothing about timing.
- The mode set is extensible exactly as ADR 0016 says; REHEARSAL arrives with the first milestone that needs it (ROADMAP: simulated rehearsal in V5, operational with live timing in the timing sub-waves).

## Rehearsal run and temporary selection (contract; spec §8.12.6 to §8.12.9)

- **Run.** Inside REHEARSAL the operator explicitly starts an *observation run* for a selected song or prepared arrangement. A run has one start, one end and an explicit outcome: **completed** (stopped by the operator and evaluated), **cancelled** (discarded) or **aborted** (interrupted; uncommitted evidence is lost and no partial profile is left). Entering REHEARSAL, selecting a song or detecting audio at the interface never starts a run. Starting a run never starts a generated layer by itself and needs no tempo entry, tap or new pedal combination: the run uses the established GO, STOP and navigation semantics plus semantic management-device commands.
- **Reference-only run.** A run is valid when every generated layer is silent. Learning never requires timing-sensitive playback to succeed.
- **Temporary rehearsal selection.** An explicit, validated, visible selection of an approved but unpublished arrangement revision, held volatile, isolated from the active and previous performance revisions (which never change). It carries the arrangement revision identity and digest, passes asset integrity and compatibility checks, is protected from housekeeping while selected (a retention root for the duration), is released explicitly, on a mode change, on restart or on selection of another revision, and never survives a restart. Commands issued before a mode transition are stale after it (the control epoch of ADR 0016). Release returns to the previously selected performance configuration unchanged.

## Acceptance gates

- **Contract gate (no hardware):** owner decision (O2 and O3 are recorded as approved). Testable with the existing mode mechanism and simulated commands.
- **Technology gate:** none.
- **Qualification (separate, never a contract gate):** real-pedal edge behaviour across the new transition (A25 extends), band rehearsal with the mode (A122).

## Alternatives

- **No new mode; rehearsal stays PERFORMANCE with a flag.** Rejected: the persistent-learning prohibition of PERFORMANCE would depend on a flag, which is the weak form of the guarantee.
- **Rehearsal inside CREATIVE.** Rejected: CREATIVE admits capture, generation and editing, which a band rehearsing a published show must not risk.

## Consequences

One more mode to display and to race-test. Operators who never use timing keep the existing modes. The mode summary in the spec and DOMAIN-MODEL must be kept in line with §10.4 when this ADR is decided.

## Validation

Transition, epoch, held-press and quiescence tests extended with the fourth mode; admission tests per matrix row; cold boot silent in PERFORMANCE.

## Acceptance record

Accepted by the owner on 2026-12-27 on the basis of decisions O2 and O3 and the run lifecycle and temporary selection above. Normative dependency: ADR 0016 (Accepted). Effects of acceptance: the mode set gains REHEARSAL as a contract (ADR 0016 keeps its text and its pointer line); the §10.4 matrix rows carry the marker "accepted, not implemented" until the implementing sub-wave (V2T) builds them; no runtime mode exists yet and cold boot remains PERFORMANCE.

## Explicitly not decided

Mode names shown on the management device; which milestone first enables the mode on the deployed core; any wire encoding.
