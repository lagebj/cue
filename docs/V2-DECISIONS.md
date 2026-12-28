# V2 decision register

Index of decisions for the V2 direction ([specification](specs/creative-performance-appliance.md), [reconciliation](specs/reconciliation.md)). **The individual ADR files are the authoritative decision records.** This register is an index that reflects each ADR's current status and is checked for consistency against the ADR files by `tests/test_v2_features.py`; if they ever differ, the ADR file governs. Accepted ADRs 0001–0015 govern the current appliance. ADRs numbered after 0015 start **Proposed** and are not authoritative until the owner accepts them. Accepted on 2026-12-20, before V2 development was authorised: 0016, 0017, 0018. The authorisation of 2026-12-25 accepted none; any later acceptance is an owner decision recorded in the ADR's Status line and mirrored in the table below (0034 on 2026-12-25, 0023 on 2026-12-26). ADR 0038 to 0041 (2026-12-27, adaptive timing, rehearsal and layer gain) were Accepted by the owner on 2026-12-27 as contracts only. ADR 0042 (2026-12-27, removable backup-media preparation and the privilege boundary) starts Proposed.

## Decision layers

A decision is kept small enough that it can be accepted on its own evidence. Each ADR states its scope and its gates:

| Layer | Meaning | Needs hardware? |
|---|---|---|
| Contract | Functional and architectural behaviour, testable with fixtures, simulated adapters and reference implementations | Never |
| Technology | Choice of an engine, library, mechanism or transport | Sometimes; recorded as a technology gate |
| Investigation | Bounded experiment ([INVESTIGATIONS](INVESTIGATIONS.md), class `software` or `hardware`); a *candidate investigation* evaluates a candidate engine, library or mechanism temporarily and in isolation and never makes it a dependency (spec §8.9) | By class |
| Qualification | Physical evidence that a configuration works ([V2-QUALIFICATION](V2-QUALIFICATION.md)); for a candidate this is a *temporary, operator-run* evaluation on the OptiPlex that installs nothing for production | Always |
| Production provisioning | Persistent installation of a selected, qualified engine, renderer or library through the documented offline provisioning and recovery mechanism, in MANAGEMENT while idle; the only stage that puts it on the appliance for production use (spec §8.9) | Operator action on the appliance |
| Implementation authorisation | Owner's explicit authorisation of V2 development, recorded 2026-12-25 in [ROADMAP](ROADMAP.md) (the former hold is lifted); independent of every layer above | n/a |
| Operational readiness | Owner declaration that a qualified configuration is fit for rehearsal or performance | Always |

A contract may be accepted and implemented before the hardware exists. That does not make the physical integration qualified. A contract gate may name only `software` investigations (enforced by the test); `hardware` investigations gate technology choices and qualification.

## ADR register

| Proposal | Question | ADR | Status | Contract gate | Technology and qualification gate | Conflicts with |
|---|---|---|---|---|---|---|
| P-state | Authoritative state, modes, command admission; import in any mode | [0016](adr/0016-appliance-state-and-mode-contract.md) | Accepted | accepted 2026-12-20 | none | none (extends ADR 0012) |
| P-isolation | Workload isolation requirements, including creative session job queues (refined 2026-12-25) | [0025](adr/0025-workload-isolation-requirements.md) | Proposed | owner decision | mechanism after I14; OptiPlex verification before heavy workloads (A28, I27) | none |
| OD-01 | Provisional song drafts in CREATIVE; clarifies ADR 0017 (owner decision 2026-12-25) | [0034](adr/0034-provisional-song-drafts-in-creative-mode.md) | Accepted | accepted 2026-12-25 | none | none (clarifies ADR 0017; amends none) |
| P04, P11 | Song, setlist and library model; appliance authority; import source; USB-only vs prepared show (accepted, including the activation-time build) | [0017](adr/0017-domain-model-and-activation-profiles.md) | Accepted | accepted 2026-12-20 | none | ADR 0008 (profile-scoped) |
| P01, P02 | STOP, completion and advancement for prepared cues | [0018](adr/0018-cue-termination-and-advancement-semantics.md) | Accepted (option A) | accepted 2026-12-20 | none; pedal ergonomics is P03 qualification | REQUIREMENTS M1 #5, ARCHITECTURE invariants |
| P05 | Logical buses, device profiles, composite scheduling | [0019](adr/0019-logical-buses-device-profiles-and-composite-scheduling.md) | Proposed | owner decision | none; physical rows via ADR 0029 | ADR 0001, 0013 (for composite cues only) |
| P05 | Physical multichannel backend | [0029](adr/0029-physical-multichannel-playback-backend.md) | Proposed | none (technology ADR) | I01–I05, A07, A11, A12, A35 | ADR 0001, 0013 |
| P08, P11, P15 | Shared storage policy, protection, transactional publication, activation preconditions; separate factory-instrument and model budgets, retained stems (refined 2026-12-25 and 2026-12-26: technical housekeeping versus operator retention, display indicator) | [0020](adr/0020-storage-policy-and-transactional-publication.md) | Accepted | accepted 2026-12-26 (owner, V4 prompt); I15 software part done | metadata technology: ADR 0036 (Proposed); power-loss on OptiPlex (A21) NOT RUN | ADR 0007 scope |
| P14 | Setlist export, archival and restoration; backup evidence; optional post-backup review (refined 2026-12-26) | [0031](adr/0031-setlist-export-archival-and-restoration.md) | Accepted | accepted 2026-12-26 (owner, V4 prompt); I17 software part done | archive container: ADR 0037 (Proposed); removable-media and clean-instance qualification (A42, A46) NOT RUN | none (extends ADR 0017, 0020; amends none) |
| P07 | Opt-in attenuation-only normalisation | [0022](adr/0022-attenuation-only-loudness-normalisation.md) | Accepted | accepted 2026-12-26 (owner, V3 prompt); I11 loudness part done | technology: ADR 0035 (Proposed); listening with FOH (A13) NOT RUN | ADR 0003 (amended, opt-in only) |
| P07 | Technology: ffmpeg ebur128 measurement and mpv volume gain | [0035](adr/0035-ffmpeg-ebur128-measurement-and-mpv-volume-gain.md) | Accepted | none (technology ADR; software architecture decision accepted 2026-12-26, owner V4 prompt) | hardware gain path, OptiPlex performance and A13 listening NOT RUN | ADR 0022 |
| P08, P11 | Technology: content-addressed files, immutable manifests and an atomic pointer for durable assets and metadata (I15 recommendation) | [0036](adr/0036-durable-asset-and-metadata-persistence.md) | Accepted | accepted 2026-12-26 (owner, PR 27 second review); V4.2 implemented format 1 (owner-authorised design, independent review of the V4.2 PR pending; see the ADR implementation record) | power-loss and ENOSPC on the OptiPlex (A21, A22) | none |
| P14 | Technology: versioned, chunked directory archive with manifest, per-chunk digests and completion marker (I17 recommendation) | [0037](adr/0037-portable-directory-archive.md) | Accepted | accepted 2026-12-26 (owner, V4.1 review); implementation is V4.3 | real removable media and clean-instance restore (A42, A46) NOT RUN | none |
| P03, P10 | Transport-independent controller protocol | [0023](adr/0023-controller-protocol.md) | Accepted | accepted 2026-12-26 | none | ADR 0015 read-only boundary (additive: `cue.status` v1 unchanged) |
| P10 | Management-device (ZenPad; formerly "smartphone") transport, power and lifecycle | [0026](adr/0026-smartphone-transport-and-lifecycle.md) | Proposed | owner decision | I12, I13, A27 | none |
| P06, P16, P17 | Capture, offline analysis, manual recipes, deterministic generation; non-destructive layer editing and selective regeneration; musical context and harmonic strategies (refined 2026-12-25) | [0024](adr/0024-creative-capture-analysis-and-offline-generation.md) | Proposed | owner decision; I06, I21, I22, I26 | synthesis engine and library after I07; capture on isolated sends (A15); a multi-passage rehearsal session on the rig (I27, A30); musical acceptance with the band (A71) | AGENTS.md audio-external rule |
| P09 | Optional local AI intent interpreter, including constrained layer editing and musical-context limits (refined 2026-12-25) | [0027](adr/0027-optional-local-ai-intent-interpreter.md) | Proposed | owner decision | model and runtime after I16; A73 | AGENTS.md audio-external rule |
| P15, P18 | Sampled instrument library and advanced synthesis: engine-independent capability catalogue and synthesis profile registry, free-only factory assets, managed synthesis assets, explicit offline provisioning, protection and removal | [0033](adr/0033-sampled-instrument-library-catalogue-and-provisioning.md) | Proposed | owner decision; I25 (contract part) and I20 (contract part), both software; contract and fixture work waits for no candidate | real-engine integration: candidate investigations I18, I23, I20 (per candidate) and I25 (candidate part), and temporary operator-run OptiPlex evaluation I19, I24, as evidence for the technology ADRs that select the sampler, synthesiser engine, format and provisioning transport; production provisioning only after selection; OptiPlex provisioning and audition (A61, A81) | AGENTS.md audio-external rule (C09) |
| P13 | Basic stereo placement, balance, width | [0021](adr/0021-basic-stereo-placement-and-rendering.md) | Proposed | owner decision; I08 | listening on the PA (A35, A38) | AGENTS.md audio-external rule |
| P13 | Advanced spatial processing | [0028](adr/0028-advanced-spatial-processing.md) | Proposed | owner decision; I09, I10, I11 | listening in the room (A38) | none |
| P21 | REHEARSAL as a fourth operating mode on the existing mode mechanism; not a creative-generation mode; learning only there (owner direction 2026-12-27) | [0039](adr/0039-rehearsal-mode.md) | Accepted (owner, 2026-12-27) | owner decision (given) | none; real-pedal edge behaviour across the new transition (A25 extends) and the band in rehearsal (A122) NOT RUN | ADR 0016 (amends the mode set and one sentence, proposed; 0016 stays Accepted) |
| P22 | A deliberate, limited exception to the performance boundary: bounded rhythmic reference observation, one shared musical clock, bounded adaptation of approved timing-sensitive layers, authored fallback, volatile state | [0038](adr/0038-bounded-rhythmic-reference-and-shared-musical-clock.md) | Accepted (owner, 2026-12-27) | owner decision (given) | estimator, tracker and stretcher technology after I28, I29, I31, I32, I33, I37; reference routing, resources and musical quality on the rig and OptiPlex (I34, I35, I36; A122 to A124) NOT RUN | spec §1.2 item 4, §6.4, SP-11 and the deferred scope; ADR 0024 input rule (proposed amendment; 0024 stays Proposed); ADR 0025 (refined by a new workload class) |
| P23 | Musical material, learned timing profiles and live timing state kept separate; progressive learning in REHEARSAL; operator approval; immutable approved revisions pinned by new performance revisions; retention and backup meaning (logical; no schema) | [0040](adr/0040-learned-timing-profiles-and-approval.md) | Accepted (owner, 2026-12-27) | owner decision (given) | learning method after I30; schema and format evolution is a separate later decision; clean-instance restore on an appliance without the reference input (A46 extends) NOT RUN | none (extends ADR 0017, 0020, 0031, 0036, 0037; amends none; persistence format 1 unchanged) |
| P24 | Per-layer timing behaviour (FREE_RUNNING, PULSE_FOLLOWING, BEAT_SYNCHRONISED), authored degradation, adaptive playback of immutable approved stems as an approved operation, and per-layer authored gain distinct from normalisation | [0041](adr/0041-layer-timing-behaviour-and-authored-layer-gain.md) | Accepted (owner, 2026-12-27) | owner decision (given) | time stretching and stem representation after I32, I33; listening under varying tempo (I34) and headroom on the rig (A124) NOT RUN | none (clarifies ADR 0018, 0022; amends none) |
| P25 | Removable backup-media discovery and explicit, destructive preparation of eligible spare USB media (exFAT, label `CUE_BACKUP`, versioned marker, generic naming) through an isolated, single-purpose privileged helper; Cue Core never runs as root | [0042](adr/0042-removable-backup-media-preparation-and-privilege-boundary.md) | Proposed | owner decision (requested; the product requirement was approved 2026-12-27) | the privilege mechanism and unit installation; real device identity, hot-plug and the exFAT toolchain on the OptiPlex NOT RUN | none (refines ADR 0031, 0037; amends none) |
| P26 | Timing knowledge persistence and archive compatibility (V4T): content-addressed timing documents and an immutable approved-revision meaning document, an explicit one-way store format transition before any timing transaction, archives at the lowest compatible format (never stripping dependencies), pins by identity and digest, extended export reconstruction identity, derived retention roots, bounded observations, T0 combined-limit measurement | [0043](adr/0043-timing-profile-persistence-and-archive-compatibility.md) | Accepted (owner, 2026-12-28; T0 authorised on merge, T1 to T6 not) | owner decision (given: OD1 to OD6) | T0 measurement of the provisional bounds against the combined archive, receipt, catalog and admission limits; power loss and ENOSPC for the transition and the timing commit (A21, A22) and clean-instance restore on real media (A46, A117) NOT RUN | none (extends ADR 0036 and 0037 by a new format number; amends none; persistence format 1 and archive format 1 unchanged) |

## Owner decisions of 2026-12-25 (final remediation of PR 23)

Explicit owner decisions, not coding-agent recommendations. They authorise the contract refinements named here and are **not** blanket acceptance of any Proposed ADR or technology choice; the ADR acceptance process is unchanged.

| Decision | Resolves | Recorded in | Effect on ADR status |
|---|---|---|---|
| OD-01 Provisional song drafts in CREATIVE | Conflict C20; the open question on clarifying ADR 0017 | [ADR 0034](adr/0034-provisional-song-drafts-in-creative-mode.md), spec §8.10.13, §10.4 | ADR 0034 Accepted; ADR 0017 remains Accepted and unrewritten (pointer only) |
| OD-02 Authored cue preview integration | The open question on V5 and V7 dependencies | spec §8.11.9, ROADMAP "Integration checkpoints" (IC1), A101 | None; ADR 0019 and 0024 stay Proposed |
| OD-03 Foreground STOP semantics (F06) | Contradiction between spec §8.2 and §8.10.8 | spec §8.10.8, ADR 0024, 0023, 0025 (Proposed, refined), A102 | None; ADR 0018 (performance STOP) unchanged |
| OD-04 Explicit stereo audition (F07) | Review impossible on a stereo-only interface | spec §8.11.8, ADR 0024, 0023 (Proposed, refined), A103 | None |

## Owner decision of 2026-12-26 (milestone V2: controller protocol and configuration)

An explicit owner decision, not a coding-agent recommendation. It accepts one contract and nothing else.

| Decision | Resolves | Recorded in | Effect on ADR status |
|---|---|---|---|
| Accept ADR 0023: implement the logical controller protocol and staged configuration contract with simulated controllers; Cue Core stays the only authority; `cue.status` v1 unchanged; PERFORMANCE the only enabled mode; wire encoding and transport deferred; no networking | The open "owner decision on the protocol scope"; scenarios that waited on `@decision:0023` | [ADR 0023](adr/0023-controller-protocol.md), [CONTROLLER-PROTOCOL](CONTROLLER-PROTOCOL.md), [CONFIGURATION-CONTRACT](CONFIGURATION-CONTRACT.md), [ROADMAP](ROADMAP.md) "V2 progress" | ADR 0023 Accepted. **ADR 0026 stays Proposed**, and so does every other Proposed ADR; the authorisation record of 2026-12-25 is unchanged |

Acceptance of the contract, its implementation as a simulation, technology selection, physical qualification, operational readiness and concert readiness are six different things; only the first two happened here.

## Owner decision of 2026-12-26 (milestone V3: loudness analysis and attenuation-only normalisation)

An explicit owner decision in the V3 milestone prompt, not a coding-agent recommendation. It accepts one contract and nothing else.

| Decision | Resolves | Recorded in | Effect on ADR status |
|---|---|---|---|
| Accept ADR 0022 on thirteen terms: optional and disabled by default; unity for existing installations; attenuation only; exploratory -18 LUFS and -2 dBTP, pending listening qualification; one gain for both channels; originals never modified; no normalised copies; bounded offline analysis deferred during playback; gain fixed per session; changes through the idle-only staged configuration contract; gain pinning in published builds belongs to V4 and ADR 0020; software evidence and listening qualification separate | Conflict C01 with ADR 0003 (amended for the opt-in only; default and test unchanged) | [ADR 0022](adr/0022-attenuation-only-loudness-normalisation.md), [LOUDNESS](LOUDNESS.md), [reconciliation](specs/reconciliation.md) | ADR 0022 Accepted. ADR 0035 (technology) stays Proposed. ADR 0019, 0020, 0025, 0026, 0028 and every other Proposed ADR are unchanged |

Acceptance of the contract, its implementation, technology selection, hardware gain-path qualification and listening qualification are different things; only the first two happened here. The owner has not approved the technology and the A13 listening has not been performed.

## Owner decision of 2026-12-26 (milestone V4: storage management, persistence and publishing; first increment V4.1)

An explicit owner decision in the V4 milestone prompt, not a coding-agent recommendation. It accepts three contracts and nothing else.

| Decision | Resolves | Recorded in | Effect on ADR status |
|---|---|---|---|
| Accept ADR 0020 (shared storage policy and transactional publication), ADR 0031 (setlist export, archival and restoration) and ADR 0035 (FFmpeg EBU R128 measurement and mpv volume gain, as a software architecture decision), with the refinements: technical housekeeping is the appliance's and musical retention the operator's, a retained song is never silently deleted for disuse, a read-only storage indicator in every mode with owner-approved thresholds (NORMAL below 85 %, LOW from 85 %, CRITICAL from 95 %, the reserve authoritative), an operator-facing logical storage management view, and an optional post-backup review that never deletes | The open owner decisions on ADR 0020, 0031 and 0035; scenarios that waited on them | [ADR 0020](adr/0020-storage-policy-and-transactional-publication.md), [ADR 0031](adr/0031-setlist-export-archival-and-restoration.md), [ADR 0035](adr/0035-ffmpeg-ebur128-measurement-and-mpv-volume-gain.md), spec §11.5, [STORAGE](STORAGE.md) | ADR 0020, 0031 and 0035 Accepted; ADR 0017 and 0022 stay Accepted; ADR 0036 and 0037 are new and Proposed; no other Proposed ADR accepted |

Acceptance of these contracts is **not** acceptance of a database or metadata persistence technology, a serialization or archive format, a new runtime dependency, a migration mechanism, hardware qualification or production deployment, and does not approve the previously proposed category budgets (only the existing V1 cache limits and the display thresholds above are numbers in force). ADR 0035's acceptance is a software decision: hardware gain-path validation, OptiPlex performance testing and A13 listening remain NOT RUN. Investigations I15 and I17 (software parts) are complete and their recommendations are Proposed ADR 0036 and ADR 0037; production implementation of the durable technology and the archive format waits for the owner (V4.2, V4.3). Physical qualification (A21, A22, A42, A46) and the ZenPad storage screen (V11) are NOT RUN.

## Owner decisions of 2026-12-26 (independent review of PR 27, V4.1 remediation)

An explicit owner decision, not a coding-agent recommendation. It records four decisions and changes the status of one ADR.

| Decision | Resolves | Recorded in | Effect on ADR status |
|---|---|---|---|
| **Imported material:** transient USB cache content stays appliance-managed (cache retention, limits and active/previous protection unchanged); imported songs *explicitly retained* in the musical library are operator-managed and never deleted automatically for disuse, age, no setlist reference or recoverability from an earlier stick; an ordinary import is not an instruction to retain | The reading of ADR 0020's allowance for "imported songs no setlist references" | ADR 0020, spec §11.5.1, STORAGE.md, reconciliation C21, scenarios | none (clarifies Accepted ADR 0020) |
| **Thresholds:** 85 % LOW and 95 % CRITICAL communicate health; they are not independent write-admission thresholds; admission is the reserve, category ceilings, pending reservations and the operation's needs; CRITICAL does not alone prohibit a safely admitted operation; reaching or threatening the reserve restricts unsafe writes at once | Open question in the PR 27 report | ADR 0020, spec §11.5.2, STORAGE.md | none |
| **ADR 0037 Accepted:** versioned directory archive, JSON manifest, content-addressed assets, SHA-256, 1 GiB chunks, streaming export, read-back verification, completion marker, transactional completion, non-overwriting restore | I17 recommendation | ADR 0037 | 0037 Proposed to **Accepted**; implementation is V4.3; real media NOT RUN |
| **(superseded by the next section)** ADR 0036 stayed Proposed until review finding F04 is resolved and the corrected contract (retained library, published revisions, active/previous selection, pending transactions) has been independently reviewed; general direction agreed (content-addressed files, immutable manifests, atomic metadata transactions, derived references, no database, no dependency) | I15 recommendation | ADR 0036 | none |

Acceptance of ADR 0037 is not V4.3 implementation, physical qualification or production readiness.

## Owner decision of 2026-12-26 (second independent review of PR 27)

| Decision | Resolves | Recorded in | Effect on ADR status |
|---|---|---|---|
| **Accept the corrected ADR 0036** (content-addressed immutable assets, JSON manifests, atomic filesystem metadata transactions, derived references, separate retained library and active/previous selection, immutable published revisions independent of activation, complete retention roots, conservative collection, explicit operator-authorised removal, non-destructive software rollback, preservation of committed V2 data, no database or new dependency without demonstrated need) | Finding F04, resolved at review | ADR 0036, I15 evidence, roadmap, reconciliation C26 | 0036 Proposed to **Accepted**; 0037 stays Accepted; no unrelated ADR changed |

It does **not** accept an exact persistence schema, production implementation, completion of V4.2, SSD or power-loss qualification, or deployment.

## Owner direction of 2026-12-27 (specification refinement: adaptive musical timing, rehearsal learning and layer gain)

An owner **product direction** of 2026-12-27, recorded as requirements, and the owner decisions O1 to O8 of the same date. The four ADRs it produced (0038 to 0041) were **Accepted by the owner on 2026-12-27** after the PR 29 review and remediation (contracts only; nothing implemented, qualified or authorised for stage use). Acceptance starts neither V4.3 nor V5 by itself and selects no mechanism or number.

| Class | Items | Where |
|---|---|---|
| **Settled owner-directed product requirements** | No click track and no manual BPM in ordinary operation; Cue follows the band; tempo and pulse estimated from suitable audio input as early as practical; approved tempo-sensitive material adapts as the band plays; repeated rehearsals improve timing knowledge; learning never silently rewrites approved material; reliability outranks sophistication; not all layers follow musical timing; per-layer gain adjustable; no complex pedal combinations | spec §7.5.1, D23 to D27 |
| **Architectural decisions (ADRs, Accepted 2026-12-27)** | The limited performance-boundary exception and the shared musical clock (0038); REHEARSAL mode (0039); timing profile lifecycle, approval authority, immutable pinning and retention (0040); layer timing classes, authored degradation, adaptive playback as an approved operation and per-layer gain (0041) | ADR 0038 to 0041, P21 to P24 |
| **Mechanism choices awaiting investigation (undecided)** | Beat and tempo estimation, tracking, learning method, stem representation, time stretching, library choice, persisted schema, process and priority mechanism | I28 to I33, I37; see "Choices deliberately not made" |
| **Hardware-dependent qualification** | Reference routing and feed, latency, worst-case CPU and thermal, adaptive-stem listening, the band without a click | I34 to I36, A122 to A124, [V2-QUALIFICATION](V2-QUALIFICATION.md) |
| **Numerical limits** | Tempo range, correction rate, phase bound, hold time, recovery, layer count, CPU budget | None proposed; each set by measurement |

**Conflicts with current Accepted or Proposed contracts and how each is handled** (details: [reconciliation](specs/reconciliation.md) C27 to C35):

| Conflict | Handling |
|---|---|
| PERFORMANCE no longer *categorically* prohibits rhythmic input (spec §1.2 item 4, §6.4, SP-11, deferred scope; ADR 0024 input rule) | Exception accepted in ADR 0038 (2026-12-27); the prohibitions remain and are amended only by that one exception; `AGENTS.md` carries the amendment |
| Approved rendered bytes plus deterministic operations versus bounded timing transformation | ADR 0038 and 0041: transformation is an approved playback operation on immutable bytes |
| Mode contract (ADR 0016 Accepted) has no REHEARSAL and says PERFORMANCE serves practice | ADR 0039 amends in part when Accepted; ADR 0016 keeps its text and gains a pointer |
| Immutable publication versus progressive timing learning | ADR 0040: separate kinds, candidate versus approved, new performance revision by reference |
| Performance backup independence versus a declared rhythmic reference requirement | ADR 0040: the requirement is declared and exposed, never substituted silently |
| Gain adjustment versus attenuation-only normalisation (ADR 0022 Accepted) | ADR 0041: three different gain concepts; 0022 unchanged; attenuation-only (owner decision O6) |
| Workload isolation (ADR 0025 Proposed) and real-time resource limits | New workload classes in spec §7.5.9 and ADR 0038; ADR 0025 becomes an *implementation prerequisite* of the timing waves (V6T0), not an acceptance dependency of ADR 0038; it stays Proposed and unaccepted |
| Timing profile approval authority | ADR 0040; owner decision O4 (approval while playback is stopped, never modifying a published revision) |
| Cue termination and required-layer failure (ADR 0018 Accepted) versus authored fallback | ADR 0041 clarifies: fallback is the contract working; an uncovered essential loss is treated as the existing failure |

**Recorded owner decisions O1 to O8 (approved 2026-12-27, PR 29 review).**

| # | Decision | Recorded in |
|---|---|---|
| O1 | **Approved.** PERFORMANCE may perform bounded, lightweight rhythmic reference analysis, musical clock tracking and approved tempo adaptation of existing musical material, as a narrow exception. It does not permit generative AI, composition, instrument rendering or generation, persistent learning, timing profile modification, unbounded analysis or unqualified processing combinations; loss of evidence or capacity degrades gracefully without compromising playback and STOP | ADR 0038, spec §7.5.2 |
| O2 | **Approved.** REHEARSAL is a distinct mode between CREATIVE and PERFORMANCE; not another creative mode, not an unrestricted PERFORMANCE | ADR 0039, spec §4 |
| O3 | **Approved, with explicit temporary selection** of approved but unpublished material, validated and isolated from the performance configuration | ADR 0039, spec §8.12.9 |
| O4 | **Approved.** Review, test and explicitly approve a candidate profile in a CREATIVE or REHEARSAL workflow while playback is stopped; never silently modifies an active or published revision; publishing creates a new immutable revision | ADR 0040, spec §8.12.4 |
| O5 | **Approved.** The logical persistence, backup, restoration, compatibility and retention contracts are resolved; V4.3 does not wait for the adaptive timing architecture; reserved capability fixtures allowed; a concrete timing persistence format must be decided and reviewed before any timing data is persisted | ADR 0040, spec §11.6, ROADMAP V4T |
| O6 | **Approved as attenuation-only.** Reduce, restore toward unity, mute or disable; never amplify beyond the original rendered level; no hidden makeup gain; layer, cue, normalisation, bus and interface or FOH gain stay distinct | ADR 0041, spec §7.6 |
| O7 | **Approved.** Adaptive timing is supported in PERFORMANCE only after accepted decisions, completed timing waves, qualified real hardware, measured workload combinations, STOP protected under load, integrated band rehearsal qualification and the owner's explicit approval; automated tests alone never suffice | ROADMAP gate, spec §14 |
| O8 | **Approved.** No invented tempo and no unreliable estimate presented as established; use an approved prior, an authored provisional GO anchor or another approved fallback, otherwise withhold or degrade as authored; free-running layers and USB setlist playback unaffected | ADR 0038, spec §7.5.5, §7.5.10 |

**ADR 0038 to 0041 Accepted (owner, 2026-12-27, PR 29 final review).** Order: 0039, 0038, 0040, 0041 (0041 after 0038; the normative graph is acyclic, spec §15.4). Acceptance records approved architectural contracts. It does **not** mean that any capability is implemented, qualified, deployed or authorised for stage use, and it selects no technology, numerical limit, persistence schema or hardware configuration. It accepts no unrelated ADR: ADR 0019, ADR 0024 and ADR 0025 stay **Proposed** (0024 carries an explicit consistency note only).

**Remaining decisions, none made by this acceptance:** the persisted timing format (needed by V4T only, never by V4.3; **decided in Accepted ADR 0043 (2026-12-28; architecture only, nothing implemented; T0 authorised on its merge, T1 to T6 not)**); the technology ADRs for the estimator, tracker, stretcher and stem representation (after I28 to I33); acceptance of ADR 0019 and ADR 0025 (implementation prerequisites); the supported reference channel, feed and interface (I36); every numerical bound (by measurement); and the O7 declaration that adaptive timing is supported, which needs real qualification.

**ADR 0043 Accepted (owner, 2026-12-28, PR 31 remediation).** The owner agreed with the independent reviewer's recommended decisions: **OD1** content-addressed integer timing documents of category `timing` in the existing store, with the immutable association correction; **OD2** an explicit durable one-way store format transition before the first format 2 timing transaction (a store that never used timing stays format 1; once format 2 it stays format 2; archives follow the lowest compatible format without stripping dependencies); **OD3** the derived capability `adaptive_timing`, refused until implementation and physical qualification; **OD4** provisional limits as starting values only, T0 expanded to the combined storage and archive limits; **OD5** committed golden format 1 fixtures from the merged V4.3 code; **OD6** staged authorisation: T0 after merge, T1 to T6 only after T0 evidence and owner confirmation. Architectural acceptance is not implementation authorisation, qualification or deployment.

**ADR 0043 T0 remediation decisions (owner, 2026-12-28, PR 32; subject to independent review and merge of PR 32).** After the T0 evidence ([INVESTIGATIONS-V4T-T0](INVESTIGATIONS-V4T-T0.md)) the owner approved **D1** 12 observations, 3 candidate versions and 16 approved revisions per song (approved knowledge is never automatically removed, condensed or replaced); **D2** 32 KiB observation, candidate and profile documents, a 4 KiB revision document, at most 40 passages, 4 transitions per passage, 3 uncertainty codes and 64 source digests, structural and byte limits independently enforced; **D3** timing documents stay ordinary archive assets with no bundling, the archive preflight accounts conservatively for allocation granularity and refuses insufficient space, real USB media measurements are outstanding qualification; **D4** the 512-receipt count-based retention is kept and no byte eviction is added; plus 512 timing songs, 24,064 logical references, a 1 GiB category ceiling (a limit, not a reservation), an 8 MiB catalog engineering target, a 16 MiB admission ceiling and the unchanged 32 MiB format limit; and the backup viability invariant, complete-published-performance rule, closure-aware grouping and refusal contract (ADR 0043 section 11). These are limits and rules, not authorisation of T1 to T6, qualification or deployment.

## Items not carried by an ADR

| Item | Why | Where |
|---|---|---|
| P03 pedal count, mapping, navigation without a screen | Physical qualification of a controller, not a software contract | [V2-QUALIFICATION](V2-QUALIFICATION.md) |
| P12 quality targets and bounds | Provisional; set by measurement on the OptiPlex | spec §13.1 |
| AGENTS.md "keep audio processing external" for V2 (C09) | Repository rule; lifted per capability by accepting ADR 0021, 0024, 0027 or 0028 | owner decision |

## Choices deliberately not made

Audio engine or framework · rhythmic onset, tempo and beat estimator · beat or phase tracker · time-stretching or pitch-preserving adaptation method and library · timing profile persisted schema and format evolution (architecture accepted in ADR 0043; limits and fields not final) · synthesis engine · synthesiser engine (Surge XT, Yoshimi and Cardinal are only candidates to qualify) · sampler or sampled-instrument renderer and instrument format (SFZ and sfizz are only preferred candidates to investigate) · instrument provisioning transport · final instrument library list · effect/plugin hosting · panning law and stereo algorithms · ML runtime and model · smartphone OS or ROM · USB accessory transport implementation · database or metadata store · archive container and serialization. Each follows an investigation and, where applicable, qualification, and then its own ADR.

## Handling

0. **Acceptance is not authorisation, and authorisation is not acceptance.** An Accepted ADR records a decision; the owner's authorisation of V2 development (ROADMAP, 2026-12-25) permits work to start but accepts no Proposed ADR. Implementation still starts from an Accepted contract ADR and planned scenarios, and releases and deployments still need the owner's direction.
0a. **Candidate investigation, hardware qualification, technology selection and production provisioning are four separate stages** (spec §8.9). A candidate is evaluated before and independently of selection; a technology ADR is proposed on software evidence and accepted only with the hardware evidence it names; contract and fixture work waits for neither; an unqualified or unselected engine or instrument is never exposed as production-ready.
1. A proposal becomes Accepted only by owner approval, recorded by changing the ADR status. In the same PR, scenarios that waited on it move from `proposed` to `planned` (or are removed if it is rejected), and the register row is updated. The tests accept this; they never name specific ADR numbers.
2. A decision that changes an accepted ADR supersedes it with bidirectional links (`Supersedes: ADR N` / `Superseded by ADR N`); ADRs 0001, 0003 and 0013 are not edited to hide history.
3. An Accepted ADR may depend (`Depends on:`) only on Accepted ADRs. An implemented scenario may be governed only by Accepted ADRs.
4. Implementation prompts start from an Accepted contract ADR and planned scenarios; if neither exists the first task is to obtain the decision.
