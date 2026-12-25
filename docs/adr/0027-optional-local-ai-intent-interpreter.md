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
- **Layer editing and musical context (refinement of 2026-12-25).** AI-assisted editing uses the same validated draft-editing commands as manual editing (ADR 0024) and can express constrained changes such as "keep everything except the trumpet", "add sparse piano in the gaps", "replace the trumpet with French horn, keeping the material where feasible", "a different cello interpretation without changing the synth", "reduce the piano" and "preserve all locked layers". It may propose but never silently alters a locked layer, deletes an asset, approves or publishes.
- **Synthesis intent (2026-12-25).** The interpreter translates descriptions into validated combinations of synthesis profiles, musical constraints and bounded parameters. It is given the profile registry, never the engine's full parameter space, and unsupported requests are reported rather than approximated (AI-14).
- The interpreter cannot bypass the precedence and locking rules: explicit operator constraints outrank its inferences, and it cannot unlock, replace, regenerate or silently invalidate a locked layer after a context change (spec §8.7.3, §8.7.8). Its operations are admitted only as the matrix of spec §10.4 states.
- **Sessions (2026-12-25).** The interpreter may interpret and refine creative intent at song, cue and layer level through the same validated commands and the precedence of spec §8.7.3. It never starts a capture, queues or starts generation, arms a slot, approves, publishes or plays anything on its own, and a session works fully with no model installed.
- The interpreter may suggest a harmonic strategy, explain uncertainty or propose recipe changes. It never invents confident source observations, never selects a scale when tonality is ambiguous, and cannot bypass deterministic validation of supported musical constraints. Manual musical interpretation stays fully available without any model, and PERFORMANCE needs neither analysis nor AI.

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

Corpus, adversarial and schema tests with a fake model (A18, A64, A73); disabling the model leaves a published show identical (A28).

## Explicitly not decided

Model, runtime, prompt format.
