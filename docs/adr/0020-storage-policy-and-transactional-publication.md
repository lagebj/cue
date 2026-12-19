# ADR 0020: Admit, retain and publish all appliance data under one storage policy with transactional publication

Status: Proposed (V2; owner approval required). **No database technology is chosen.**

Proposal reference: P08, P11 (spec §11). Specification: [creative-performance-appliance](../specs/creative-performance-appliance.md). Register: [V2-DECISIONS](../V2-DECISIONS.md).

## Context

ADR 0006/0007 bound and protect the USB cache only. V2 adds captures, drafts, renders, published builds, models and logs on a 128 GB SSD. Conflict: C07.

## Proposal

- One shared admission policy with category ceilings and a global free-space reserve (the 15 GiB reserve of ADR 0007 keeps precedence); admission accounts for staging and concurrent reservations; bytes shared by reference are counted once.
- Protected classes (active and previous published builds, pinned, approved, playing, pending transaction) are never evicted; when nothing safe remains new work is refused, never the show.
- Publication is transactional (stage, verify digests, atomically switch the active pointer, keep the previous build, recover after power loss) following the ADR 0006 pattern. Imported audio needed by a build is owned by the build.
- Metadata and manifest persistence technology and migration are selected after I15.

## Alternatives

- Per-feature private quotas (rejected: double counting, no global reserve)
- Manual cleanup by the operator (rejected: spec §11.1)

## Consequences

The existing cache keys and semantics must remain valid; migration must be idempotent and rollback compatible.

## Validation

Fault injection at each boundary (A21), stress (A22), A06, A20, A23.

## Explicitly not decided

Storage technology, exact byte values (spec values are proposals).
