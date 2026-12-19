# V2 decision register

Index of decisions for the V2 direction ([specification](specs/creative-performance-appliance.md), [reconciliation](specs/reconciliation.md)). Accepted ADRs 0001–0015 govern the current appliance. ADRs 0016–0024 are **Proposed**: they are not authoritative and no code may rely on them until the owner accepts them. Status here is a pointer; the ADR file is the record.

| Proposal | Question | ADR | Status | Conflicts with | Gate before acceptance |
|---|---|---|---|---|---|
| P01, P02 | Normal STOP, completion and advancement for prepared cues; GO while playing | [0018](adr/0018-cue-termination-and-advancement-semantics.md) | Proposed, **owner decision** | REQUIREMENTS M1 #5, ARCHITECTURE invariants | Rehearsal trial with pedal |
| P04, P11 | Domain model, immutable assets, USB-only vs prepared show | [0017](adr/0017-domain-model-and-activation-profiles.md) | Proposed | ADR 0008 (profile-scoped) | none (contract only) |
| P05 | Shared-clock multichannel playback and device profiles | [0019](adr/0019-multichannel-playback-and-device-profiles.md) | Proposed | ADR 0001, 0013 (for composite cues) | I01–I05 on a four-output interface |
| P08, P11 | One storage admission policy, protection, transactional publication | [0020](adr/0020-storage-policy-and-transactional-publication.md) | Proposed | ADR 0007 scope | I15 |
| P13 | Stereo placement, width, movement rendering | [0021](adr/0021-stereo-spatialization-and-rendering.md) | Proposed | AGENTS.md audio-external rule | I08–I11 |
| P07 | Opt-in attenuation-only normalisation | [0022](adr/0022-attenuation-only-loudness-normalisation.md) | Proposed | ADR 0003 | I11 (measurement) and owner values |
| P03, P10 | Bidirectional protocol and wired phone transport | [0023](adr/0023-bidirectional-controller-protocol-and-phone-transport.md) | Proposed | ADR 0015 read-only boundary | I12, I13 |
| P06, P09 | AI as constrained interpreter; capture and analysis | [0024](adr/0024-constrained-ai-intent-and-capture.md) | Proposed | AGENTS.md audio-external rule | I06, I07, I16 |
| P12 | Quality targets and bounds | none (spec §13.1) | Provisional | none | OptiPlex measurements |
| | Workload isolation, authoritative state, modes | [0016](adr/0016-creative-workload-isolation-and-appliance-state.md) | Proposed | none (extends ADR 0012) | I14 |

## Choices deliberately not made

Audio engine or framework · synthesis engine · effect/plugin hosting · panning law and stereo algorithms · ML runtime and model · smartphone OS or ROM · USB accessory transport implementation · database or metadata store. Each follows a focused investigation ([INVESTIGATIONS](INVESTIGATIONS.md)) and target-hardware measurement, and then its own ADR.

## Handling

1. A proposal becomes Accepted only by owner approval, recorded by editing the ADR status in the PR that implements it or in a dedicated documentation PR.
2. A decision that changes an accepted ADR supersedes it with bidirectional links; ADRs 0003, 0001 and 0013 are not edited to hide history.
3. Implementation prompts start from an Accepted ADR and a planned feature file; if neither exists, the first task is to obtain the decision.
