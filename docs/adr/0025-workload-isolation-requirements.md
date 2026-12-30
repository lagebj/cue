# ADR 0025: Require creative workloads to be isolated from Performance Mode and verified before they run on an appliance

Status: Proposed (V2; owner approval required). Nothing implemented.

Proposal reference: P-isolation (spec §3, §4.1, §13.1). Specification: [creative-performance-appliance](../specs/creative-performance-appliance.md). Register: [V2-DECISIONS](../V2-DECISIONS.md).

Depends on: ADR 0016

## Decision scope

Contract: the isolation requirements. The concrete mechanism (process model, resource limits, priorities) is a later technology decision after I14; the OptiPlex benchmark is qualification of that mechanism.

## Context

Creative, analysis and AI work must not disturb playback or STOP. Splitting this from ADR 0016 lets the domain model proceed without OptiPlex worker-load benchmarks.

## Proposal

- Creative workers run outside the playback process; a worker crash, stall or memory exhaustion cannot interrupt playback, STOP, status publication or the control plane.
- Workers are bounded in time, memory, CPU, bytes and lifetime, and are cancellable; at most one heavyweight job initially.
- PERFORMANCE has no dependency on any worker being installed.
- **Foreground and background (OD-03, 2026-12-25).** Exactly one foreground slot exists; an ordinary render is background and never becomes the STOP target implicitly; STOP never cancels a background worker or the pending queue; explicit cancellation of a background or pending job preserves committed sources and leaves no partial asset valid.
- **Creative session jobs (2026-12-25, spec §8.10.8).** Queues of analysis and render jobs are explicit and bounded; at most one foreground capture or audition and initially one heavyweight job run; a queued job starts only in CREATIVE and never when it would interfere with an active capture, violate storage admission, use invalid source dependencies or target a stale revision; heavyweight jobs are deferred during an active batch capture; cancellation of a job never cancels a capture and the reverse. Session state and the job queue never resume recording or generation after a restart.
- **Before a resource-intensive workload is enabled on an operational appliance, the isolation is verified on the OptiPlex** (playback xruns and STOP latency under worker load and worker crash). Until then such workloads stay disabled by default.
- Software milestones may use fake workers and simulated load to test the contract.

## Investigation note (2026-12-29, V6 preparation; no status change, nothing qualified)

The physical-playback investigation ([PHYSICAL-PLAYBACK](../PHYSICAL-PLAYBACK.md) section 9) records implications for the mechanism chosen after I14: the audio executor works to a block deadline (5.3 ms in the measured configuration), so a worker sharing its core can cause an underrun; the measured cost of the reference renderer grows linearly with layers (11.7 to 1.5 audio seconds per CPU second from two to sixteen layers in the devcontainer, not the OptiPlex), so a layer budget derived from OptiPlex measurement is a prerequisite; STOP, status and the executor must not wait on any worker. Counters for underruns, deadline misses, worst block time and CPU are collected by the experimental tool and would be the V6T0 measurements. This ADR remains Proposed and unaccepted, and no workload isolation has been qualified.

## Acceptance gates

- **Contract gate (no hardware):** Owner decision on the requirements.
- **Technology gate:** Mechanism selection after I14.
- **Qualification (separate, never a contract gate):** OptiPlex worker-load and crash tests (A28) before enabling heavy workloads.

## Alternatives

- Threads inside the playback process (rejected: no fault containment)

## Consequences

More process management and IPC; mechanism choice is deferred.

## Validation

Fault-injection tests with fake workers (A28); hardware measurement is qualification.

## Explicitly not decided

Process model, IPC mechanism, cgroup or priority settings.
