# ADR 0017: Introduce a song, cue, layer and asset model with an explicit USB-only versus prepared-show profile

Status: Proposed (V2; owner approval required). Nothing implemented.

Proposal reference: P04, P11 (spec §5). Specification: [creative-performance-appliance](../specs/creative-performance-appliance.md). Register: [V2-DECISIONS](../V2-DECISIONS.md).

## Decision scope

Contract: logical model and profile semantics. Persistence technology is not decided here (ADR 0020 and its later mechanism).

## Context

A cue today is one root-level file ordered by ADR 0002; ADR 0008 activates an inserted setlist automatically when idle. V2 needs layers, stable asset identity and shows that survive USB removal or replacement. Conflicts C06, C12.

## Proposal

- Every USB file becomes a logical one-layer cue on Bus A through an adapter; ADR 0002 ordering and the import rules are unchanged.
- Immutable assets are identified by stable ID plus content digest; filenames are labels. A published build is an immutable manifest and its dependency closure.
- Two persisted profiles, switched only while idle: **USB-only** (default on existing installations; ADR 0008 unchanged) and **prepared show** (explicit selection; USB insertion may stage but never replaces the show). A missing or corrupt selected build is NOT READY, never a silent substitution.
- A prepared show may be **activated persistently only when ADR 0020 guarantees** complete dependency closure, integrity, immutable publication, protection of active and previous builds, transactional activation, rollback, bounded storage and recovery. Simulated playback against immutable fixtures does not need it.

## Acceptance gates

- **Contract gate (no hardware):** Owner decision on P04 and the model vocabulary.
- **Technology gate:** None.
- **Qualification (separate, never a contract gate):** None.

## Alternatives

- One profile with auto-activation always (rejected: a concert set could change on USB insertion)
- Replace the USB workflow with published shows only (rejected: breaks the original workflow)

## Consequences

The manifest schema becomes a compatibility surface; re-imports with renamed files need an explicit reconciliation step.

## Validation

Legacy-adapter equivalence tests over every existing ordering scenario; A06, A20 with fixtures.

## Explicitly not decided

Manifest serialisation, identifier scheme, persistence technology.
