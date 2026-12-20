# ADR 0027: Constrain the optional local AI to proposing validated recipes from creative intent

Status: Proposed (V2; owner approval required). Nothing implemented.

Proposal reference: P09 (spec §9). Specification: [creative-performance-appliance](../specs/creative-performance-appliance.md). Register: [V2-DECISIONS](../V2-DECISIONS.md).

Depends on: ADR 0024

## Decision scope

Contract: the interpreter boundary and validation. The model and runtime are not chosen and are selected only after I16. Manual creation (ADR 0024) never depends on this ADR.

## Context

The specification adds a local text model that interprets creative and spatial intent. AI must stay optional.

## Proposal

- The interpreter only proposes a structured draft against a versioned capability registry; deterministic validation decides (AI-03, AI-04); its output is untrusted data (AI-09).
- It never activates, publishes, deletes, changes settings or issues audio or HID commands (AI-05); spatial intent resolves to the same validated parameters as manual edits (AI-11).
- It runs only in CREATIVE or MANAGEMENT, never in PERFORMANCE, and is replaceable by manual editing at any time (AI-07).
- The validation and adapter contract is testable with a scripted fake model.

## Acceptance gates

- **Contract gate (no hardware):** Owner decision on the boundary.
- **Technology gate:** Model and runtime after I16.
- **Qualification (separate, never a contract gate):** OptiPlex latency and RAM measurements (I16); musician assessment of interpretation quality (A18, A28).

## Alternatives

- Cloud or remote inference (rejected: offline principle)
- AI-generated audio (rejected: spec §9.1)

## Consequences

Model files compete for the SSD and RAM budget; quality is judged by musicians.

## Validation

Corpus, adversarial and schema tests with a fake model (A18); disabling the model leaves a published show identical (A28).

## Explicitly not decided

Model, runtime, prompt format.
