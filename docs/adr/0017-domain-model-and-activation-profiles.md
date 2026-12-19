# ADR 0017: Introduce a song, cue, layer and asset model with an explicit USB-only versus prepared-show profile

Status: Proposed (V2; owner approval required). Nothing implemented.

Proposal reference: P04, P11 (spec §5). Specification: [creative-performance-appliance](../specs/creative-performance-appliance.md). Register: [V2-DECISIONS](../V2-DECISIONS.md).

## Context

A cue today is one root-level file ordered by ADR 0002; ADR 0008 activates an inserted setlist automatically when idle. V2 needs layers, stable asset identity and shows that survive USB removal or replacement. Conflict: C06, C12.

## Proposal

- Every USB file becomes a logical one-layer cue on Bus A through an adapter; the ADR 0002 ordering and import rules are unchanged.
- Immutable assets are identified by stable ID plus content digest; filenames are labels. A published build is an immutable manifest and its dependency closure.
- Two persisted profiles, switched only while idle: **USB-only** (default on existing installations, ADR 0008 auto-activation unchanged) and **prepared show** (explicit selection; USB insertion may stage but never replaces the show). A missing or corrupt selected build is NOT READY, never a silent substitution.
- Manifest serialisation, identifiers and the metadata store technology are **not** decided here (see ADR 0020).

## Alternatives

- One profile with auto-activation always (rejected: a concert set could change on USB insertion)
- Replace the USB workflow with published shows only (rejected: breaks the original workflow)

## Consequences

Manifest schema becomes a compatibility surface; renamed re-imports need an explicit reconciliation UI.

## Validation

Legacy-adapter equivalence tests over every existing cue.feature ordering scenario; A06, A20.

## Explicitly not decided

Manifest format, identifier scheme, persistence technology.
