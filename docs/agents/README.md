# Agent reference index

Read only what is relevant to the current task.

- Product behavior and safety: [REQUIREMENTS](../REQUIREMENTS.md)
- Architecture, hardware boundaries and platform: [ARCHITECTURE](../ARCHITECTURE.md)
- Operational status contract and display integration: [DISPLAY](../DISPLAY.md); wired display runbook: [DISPLAY-HARDWARE-VALIDATION](../DISPLAY-HARDWARE-VALIDATION.md); dedicated tablet provisioning: [DISPLAY-PROVISIONING](../DISPLAY-PROVISIONING.md), [ADR 0032](../adr/0032-dedicated-android-display-device.md); Android build: [android/README](../../android/README.md)
- Scope and milestones: [ROADMAP](../ROADMAP.md) (M1-M9 shipped appliance, V0-V12 proposed V2 sequence)
- V2 specification, traceability and conflicts: [specs/README](../specs/README.md), [specification](../specs/creative-performance-appliance.md), [reconciliation](../specs/reconciliation.md)
- V2 domain model, mode mechanism, legacy adapter and simulated prepared-cue contract (V1 milestone): [DOMAIN-MODEL](../DOMAIN-MODEL.md)
- V3 loudness analysis and opt-in attenuation-only normalisation (ADR 0022; technology ADR 0035, Accepted as a software architecture decision): [LOUDNESS](../LOUDNESS.md), [I11 evidence](../INVESTIGATIONS-I11.md)
- V4 storage policy, operator-facing storage contracts and post-backup review (ADR 0020, 0031 Accepted; archive ADR 0037 and persistence ADR 0036 Accepted): [STORAGE](../STORAGE.md), [I15 evidence](../INVESTIGATIONS-I15.md), [I17 evidence](../INVESTIGATIONS-I17.md)
- V4.2 durable store (`cue/store/`, format 1, publication, activation, recovery, shared admission): [STORAGE](../STORAGE.md) "Durable store", [ADR 0036](../adr/0036-durable-asset-and-metadata-persistence.md) implementation record
- V4.3 backup, restoration and removable media (`cue/archive/`, `cue/backup/`, `cue/media/`, store evidence and archival): [BACKUP-AND-RESTORE](../BACKUP-AND-RESTORE.md), [MEDIA-PREPARATION](../MEDIA-PREPARATION.md), [ADR 0042](../adr/0042-removable-backup-media-preparation-and-privilege-boundary.md) (Proposed). Never format a real device in development or tests; use `FakeMediaSystem` and `MockPreparer`.
- V4T timing knowledge persistence and archive compatibility (**ADR 0043 Accepted 2026-12-28 as architecture only; nothing implemented**; persistence format 1 and archive format 1 unchanged; V4.3 is software complete and merged): [ADR 0043](../adr/0043-timing-profile-persistence-and-archive-compatibility.md) and the V4T plan in [ROADMAP](../ROADMAP.md). Staged authorisation: after merge only **T0** (golden fixtures and combined-limit measurement) is authorised; T1 to T6 need T0 evidence and owner confirmation. Never persist timing data before then.
- V2 controller protocol and configuration contract (simulation only, ADR 0023): [CONTROLLER-PROTOCOL](../CONTROLLER-PROTOCOL.md), [CONFIGURATION-CONTRACT](../CONFIGURATION-CONTRACT.md)
- V4T timing persistence (ADR 0043 Accepted; T0 evidence only, T1 to T6 not authorised): [INVESTIGATIONS-V4T-T0](../INVESTIGATIONS-V4T-T0.md)
- V2 decisions (Proposed V2 ADRs), investigations and hardware gates: [V2-DECISIONS](../V2-DECISIONS.md), [INVESTIGATIONS](../INVESTIGATIONS.md), [V2-QUALIFICATION](../V2-QUALIFICATION.md)
- V2 development authorisation (owner decision 2026-12-25), its history, readiness record, V1 protection guardrails and the remaining physical qualification: [ROADMAP](../ROADMAP.md); V1 release, backup and rollback strategy: [RELEASE-AND-RECOVERY](../RELEASE-AND-RECOVERY.md)
- V2 behaviour scenarios and their status tags: `features/v2/` (implemented behaviour stays in `features/cue.feature`)
- Local development, authentication, skills and test workflow: [devcontainer guide](../../.devcontainer/README.md)

Record durable architecture changes in `docs/adr/` with context, decision, alternatives, consequences and validation. Record observed inherited architectural residue only when it exists; do not fabricate ARR history. Use the relevant shared governance and testing skills. The requirements document is the current behavior contract; maintain alignment between requirements, tests and implementation.
- Adaptive musical timing, REHEARSAL mode, timing profiles and per-layer gain (specification refinement 2026-12-27; Accepted (contract only) ADR [0038](../adr/0038-bounded-rhythmic-reference-and-shared-musical-clock.md), [0039](../adr/0039-rehearsal-mode.md), [0040](../adr/0040-learned-timing-profiles-and-approval.md), [0041](../adr/0041-layer-timing-behaviour-and-authored-layer-gain.md); spec §4.2, §7.5, §7.6, §8.12, §11.6; scenarios `features/v2/musical-timing.feature`). **Not implemented and not accepted**: PERFORMANCE keeps its existing prohibitions until the owner accepts ADR 0038.
