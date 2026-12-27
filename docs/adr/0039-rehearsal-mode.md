# ADR 0039: Add a distinct REHEARSAL mode to the appliance mode contract

Status: Proposed (V2; owner approval required). Nothing implemented.

Proposal reference: P21 (spec §4, §4.2, §10.4). Specification: [creative-performance-appliance](../specs/creative-performance-appliance.md). Register: [V2-DECISIONS](../V2-DECISIONS.md).

Depends on: ADR 0016

Amends (proposed, effective only on acceptance): the mode set of ADR 0016 and the sentence of its owner decision that PERFORMANCE serves practice and live shows. ADR 0016 stays Accepted and unrewritten; it carries a one-line pointer to this ADR. The mode mechanism (epoch, idle-only transitions, quiescence) is reused unchanged.

## Decision scope

Contract: one additional operating mode and the admission of operations in it. No implementation, no new controller wire operation, no persisted field.

## Context

Today PERFORMANCE means "concert and rehearsal playback". The owner direction of 2026-12-27 needs a place where the band plays with Cue, the same engine as PERFORMANCE is exercised, timing evidence may be collected and candidate timing profiles may be trialled, without turning PERFORMANCE into a learning mode and without making rehearsal a creative-generation mode. Conflict C28.

## Proposal

- Modes: **PERFORMANCE** (published and selected performance material, approved timing profile, bounded adaptation, simple GO, STOP and navigation; no persistent learning, no profile change, no generation, no unapproved arrangement change), **REHEARSAL** (playing approved or explicitly selected rehearsal material with the band through the same playback and timing engine intended for PERFORMANCE; observing timing; collecting bounded evidence; evaluating layer timing behaviour; trialling candidate timing profiles; repeating songs and passages; **not** a creative-generation mode), **CREATIVE** and **MANAGEMENT** as accepted.
- "Rehearsal material" means approved arrangement revisions, selected explicitly; unapproved draft audio is auditioned in CREATIVE only. (Open owner question O3: may an approved but unpublished revision be rehearsed.)
- **Lifecycle (unchanged mechanism).** Cold boot is silent and PERFORMANCE. Mode changes are explicit and idle-only, increment the control epoch, clear pending mode-specific commands and require fresh button edges. A mode change never starts playback, recording, generation or estimation-driven audio. REHEARSAL adds no mandatory pedal combination. Display disconnection never triggers playback or changes mode. Existing V1 operation is unchanged and is PERFORMANCE.
- **Admission** is the single authoritative matrix of spec §10.4, extended with REHEARSAL rows; spec §4.2 only summarises by class.
- Entering REHEARSAL or PERFORMANCE requires creative jobs cancelled and joined, as for PERFORMANCE today. Entering CREATIVE or MANAGEMENT requires all audio ended.
- **Learning is a REHEARSAL privilege** (ADR 0040): evidence accumulates in bounded volatile memory during a run and is committed only while idle through the shared storage admission. PERFORMANCE persists nothing about timing.
- The mode set is extensible exactly as ADR 0016 says; REHEARSAL arrives with the first milestone that needs it (ROADMAP: simulated rehearsal in V5, operational with live timing in the timing sub-waves).

## Acceptance gates

- **Contract gate (no hardware):** owner decision. Testable with the existing mode mechanism and simulated commands.
- **Technology gate:** none.
- **Qualification (separate, never a contract gate):** real-pedal edge behaviour across the new transition (A25 extends), band rehearsal with the mode (A122).

## Alternatives

- **No new mode; rehearsal stays PERFORMANCE with a flag.** Rejected: the persistent-learning prohibition of PERFORMANCE would depend on a flag, which is the weak form of the guarantee.
- **Rehearsal inside CREATIVE.** Rejected: CREATIVE admits capture, generation and editing, which a band rehearsing a published show must not risk.

## Consequences

One more mode to display and to race-test. Operators who never use timing keep the existing modes. The mode summary in the spec and DOMAIN-MODEL must be kept in line with §10.4 when this ADR is decided.

## Validation

Transition, epoch, held-press and quiescence tests extended with the fourth mode; admission tests per matrix row; cold boot silent in PERFORMANCE.

## Explicitly not decided

Mode names shown on the management device; which milestone first enables the mode on the deployed core; any wire encoding.
