# ADR 0024: Constrain the local AI to interpreting creative intent and keep capture and analysis out of Performance Mode

Status: Proposed (V2; owner approval required). **No model, runtime or synthesis engine is chosen.**

Proposal reference: P06, P09 (spec §8, §9). Specification: [creative-performance-appliance](../specs/creative-performance-appliance.md). Register: [V2-DECISIONS](../V2-DECISIONS.md).

## Context

The specification adds audio capture, note analysis and a text model that proposes recipes. AGENTS.md keeps audio processing external; no model or capture exists. Conflict: C09.

## Proposal

- The model only proposes a structured draft against a versioned, installed capability registry; deterministic validation (AI-03, AI-04) decides; output is untrusted data (AI-09). It never activates, publishes, deletes, changes settings or issues commands.
- Capture and analysis occur only in CREATIVE, bounded by time and bytes, selected input only, no pass-through; capture-first is the initial path, live experimentation optional after qualification.
- Manual recipe editing always works. PERFORMANCE has no dependency on the model, runtime, capture hardware or network; models are provisioned at explicit maintenance time with recorded versions and licences.

## Alternatives

- Cloud or remote inference (rejected: offline principle)
- AI-generated audio (rejected: spec §9.1)

## Consequences

Large model files compete for the SSD and RAM budget; quality is judged by musicians, not a score.

## Validation

I06, I07, I14, I16; A15–A19, A28.

## Explicitly not decided

Model, runtime, synthesis engine, plugin hosting, analysis library.
