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

## Acceptance gates

- **Contract gate (no hardware):** Owner decision; I06 (software, on fixtures) on analysis quality.
- **Technology gate:** Synthesis engine, analysis library and plugin hosting each need their own later ADR.
- **Qualification (separate, never a contract gate):** Capture from isolated rehearsal sends and musical acceptance (A15, A16); OptiPlex cost measurements (I07).

## Alternatives

- Make AI the only way to create recipes (rejected: AI-07, manual workflow must stand alone)

## Consequences

Captures and renders compete for the SSD budget (ADR 0020).

## Validation

Fixture-based tests of recipe validation, deterministic rendering and refusal in PERFORMANCE (A15-A17).

## Explicitly not decided

Synthesis engine, analysis library, plugin hosting.
