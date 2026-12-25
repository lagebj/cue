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
- **Songs and setlists (ADR 0017).** Bytes shared by songs and setlists are stored and counted once, with reference counts. **Deleting a setlist** is allowed unless it is the active or the retained previous one, and it leaves its songs in the library. **Deleting a song** is blocked while any setlist references it; the controller lists those setlists, and the operator removes the song from them and then deletes it in two deliberate steps. Every deletion shows its consequences first. **Automatic reclaim** is limited to disposable data: abandoned staging, old drafts, and imported songs that no setlist references and that carry no created content. Songs with created or approved content, pinned songs and anything in an active or previous setlist are never reclaimed without the operator; when space runs out the appliance refuses new work and never removes songs. Unreferenced, unprotected songs are listed as reclaimable so storage can be managed from MANAGEMENT.
- Publication is transactional (stage, verify digests, atomically switch the active pointer, keep the previous build, recover after power loss), following ADR 0006. Imported audio needed by a build is owned by the build.
- **Persistent prepared-show activation is permitted only when all of these hold:** complete dependency closure; asset integrity; immutable publication; protection of active and previous builds; transactional activation; safe rollback; bounded storage; recovery after interruption or power loss.
- **Sampled instruments, synthesis assets and AI models are three separate categories (refinement of 2026-12-25; supersedes the specification's former shared 8 GiB "models and instruments" allowance).** Factory instruments (ADR 0033) have an initial library target of 5 to 8 GiB and an initial configurable ceiling of 10 GiB; AI models keep a separately configurable budget. Neither raises the global reserve or weakens the minimum free-space protections, and the sum of all ceilings plus the reserve must be reconciled with the physical SSD (spec §11.1). Admission of an instrument installation counts its peak footprint (archive, extraction, temporary downloads, scratch and concurrent reservations). Installed factory instruments are persistent managed assets: ordinary cache eviction and creative cleanup never remove them; removal is explicit and lists the editing it would end. Approved and published audio never depends on them.
- **Synthesis engines, presets and wavetables (ADR 0033, 2026-12-25)** are the second of those categories, a managed factory category with an initial budget of about 1 GiB, the same protection as instruments and no runtime download; the summed ceilings plus the reserve are reconciled in spec §11.1.
- **Creative session material (ADR 0024, 2026-12-25)** (source captures, alternative takes, analysis results, pending job reservations, rendered candidates, retained stems and staging) is accounted within the existing creative working and durable categories under their protection classes, bounded by configurable limits on capture duration, captures per session, total session storage, pending jobs, job duration and retained alternatives, and reserved at admission together with queued jobs; disposable captures and abandoned candidates fall under the bounded retention policy, explicitly retained and referenced material keeps its protection, and a failed or interrupted capture or job never exposes an incomplete asset as valid.
- **Independently retained layer stems (ADR 0024)** are ordinary creative assets within the existing categories: working drafts in the creative working set, approved, pinned and published stems in the durable category, bytes shared between revisions and candidates counted once by content, and protection classes unchanged. Obsolete, disposable and unreferenced candidates stay under bounded automatic retention.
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
