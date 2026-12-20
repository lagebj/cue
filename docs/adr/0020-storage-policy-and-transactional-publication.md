# ADR 0020: Admit, retain and publish all appliance data under one storage policy that includes the USB cache

Status: Proposed (V2; owner approval required). Nothing implemented.

Proposal reference: P08, P11 (spec §11). Specification: [creative-performance-appliance](../specs/creative-performance-appliance.md). Register: [V2-DECISIONS](../V2-DECISIONS.md).

Depends on: ADR 0017

## Decision scope

Contract: shared admission, protection, transactional publication, activation preconditions and rollback. The metadata store technology and migration mechanism are not decided here.

## Context

ADR 0006/0007 bound and protect the USB cache only. V2 adds captures, drafts, renders, published builds, models and logs on a 128 GB SSD. Conflict C07.

## Proposal

- One shared admission policy: the existing USB cache (ADR 0007: 20 GiB total, 8 GiB per setlist, 15 GiB reserve, one previous generation) is a category of it, not a separate budget; existing `cache.*` keys keep their meaning. New categories (creative working set, durable published audio, models, logs) have ceilings; the global free-space reserve takes precedence; bytes shared by reference are counted once; admission accounts for staging and concurrent reservations.
- Protected classes (active and previous published builds, pinned, approved, playing, pending transaction) are never evicted; when nothing safe remains new work is refused, never the show. Routine manual cleanup is not an operational requirement.
- Publication is transactional (stage, verify digests, atomically switch the active pointer, keep the previous build, recover after power loss), following ADR 0006. Imported audio needed by a build is owned by the build.
- **Persistent prepared-show activation is permitted only when all of these hold:** complete dependency closure; asset integrity; immutable publication; protection of active and previous builds; transactional activation; safe rollback; bounded storage; recovery after interruption or power loss.
- Simulated composite playback may use immutable fixtures before this subsystem exists. Pinned gains (ADR 0022) integrate with the manifest once publication exists.

## Acceptance gates

- **Contract gate (no hardware):** Owner decision on categories and protection; I15 (software) on the transaction mechanism.
- **Technology gate:** Metadata store and migration mechanism after I15.
- **Qualification (separate, never a contract gate):** Power-loss and ENOSPC behaviour on the OptiPlex SSD (A21, A22).

## Alternatives

- Per-feature private quotas (rejected: double counting, no global reserve)
- Manual cleanup by the operator (rejected: spec §11.1)

## Consequences

The existing cache keys and semantics stay valid; migration must be idempotent and rollback compatible.

## Validation

Fault injection at each boundary (A21), stress (A22), A06, A20, A23, all with simulated storage.

## Explicitly not decided

Storage technology, exact byte values (spec values are proposals; verify against the real SSD).
