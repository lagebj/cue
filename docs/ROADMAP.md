# Roadmap

1. Foundation: agreed architecture, requirements, state model and tests.
2. First vertical slice (M1; software implemented, audible ALSA output on the OptiPlex confirmed by the owner, remaining acceptance steps tracked in `docs/ACCEPTANCE.md`): explicit local directory, terminal commands via SSH, mpv/ALSA adapter, explicit audio device, real WAV playback. Validate stop/end/error semantics and startup silence on Dell.
3. USB import (M2; software implemented, physical acceptance pending per `docs/ACCEPTANCE.md`): transactional bounded cache, validated audio, read-only removable media discovery, idle-only activation and fault injection.
4. HID (M3; software implemented, physical acceptance pending per `docs/ACCEPTANCE.md`): evdev selection by configured identity, press-edge mapping to GO/STOP/NEXT/PREVIOUS, repeat/held-button suppression, reconnect and resynchronisation safety, narrow udev permissions; spare-keyboard test then real pedal. Rehearsal navigation (RESET, PREVIOUS from COMPLETE), automatic idle-time setlist activation and an optional long-press RESET gesture remove the need for a terminal in normal operation.
5. Appliance lifecycle (M4; software implemented, physical acceptance per `docs/ACCEPTANCE.md`): headless mode, unprivileged systemd service, installer, automatic USB audio interface selection, power-button shutdown, offline operation, diagnostics and `docs/QUICKSTART.md`.
6. Operational status (M5; software implemented, physical acceptance per `docs/ACCEPTANCE.md`): versioned read-only status file in `/run/cue`, terminal reference dashboard, readiness and freshness model, visible failed imports, fixtures and `docs/DISPLAY.md` for a future USB display (ADR 0015). No display hardware or transport is part of M5.
7. Appliance qualification (M7A; partially complete, 2026-12-19): deployment of `a37908f`, M2 and M3 behaviour with the spare keyboard, the iD4, M5 status, three offline cold boots and USB import and cache scenarios were executed on the OptiPlex; remaining tests are recorded as operator-accepted risk or blocked by hardware in `docs/ACCEPTANCE.md`. Two inherited defects were corrected (indeterminate ALSA reads, managed controller udev rule).
8. Physical display integration (M8; **software implemented in PR 12 (ADR 0030); physical validation PARTIAL (2026-12-20: app, AOA, rendering, live status and HID following verified on the ZenPad; defect D1, recovery after some cable pulls, fixed and retested on the tablet; other rows still NOT RUN)**; first priority of the V1 hardware work alongside V2 development, see below): an optional independent USB adapter (`cue.display`, Android Open Accessory), a native Android display app (`android/`; current candidate an ASUS ZenPad P01Z, not a permanent requirement), an operator runbook ([DISPLAY-HARDWARE-VALIDATION](DISPLAY-HARDWARE-VALIDATION.md)) and ACCEPTANCE M8 rows. Hardware results and open defects: ACCEPTANCE M8. Dedicated-device provisioning (Device Owner, kiosk, maintenance PIN, reversible hiding; PR 16, [ADR 0032](adr/0032-dedicated-android-display-device.md), [DISPLAY-PROVISIONING](DISPLAY-PROVISIONING.md)) is implemented and was exercised on the ZenPad on 2026-12-20 (ownership removal and operation without ADB not run; ACCEPTANCE M8b). PR 17 (2026-12-21, 2026-12-25) then qualified USB power for a three-hour rehearsal-like run at a locked brightness of 35/255 and the tablet and host lifecycle on the short cable (ACCEPTANCE "PR 17"): a tablet that is off needs its power button, and **defect D3 (the display did not always reconnect after a host start because the kernel renumbers the USB buses) was fixed in PR 18 and accepted by the owner on 2026-12-25, verified on two boots only**. Cable reach is blocked by hardware, higher brightness is excluded by owner decision, week and month storage, depletion and mounting remain unqualified, and the milestone is **not complete**.
9. Stage qualification (V1, unfinished; tracked as V0 below): extended USB cable, feedback/display, level and noise checks, effects bypass, rack integration and rehearsal stress testing.

Do not purchase hardware to complete milestones 1–2. Do not declare stage-ready until hardware and failure tests pass.

## V2 development authorisation (owner decision, 2026-12-25)

**Status: V2 DEVELOPMENT IS AUTHORISED (owner decision, 2026-12-25; effective when PR 20 is merged).** The V2 implementation hold that existed from PR 11 until this change is lifted. This section is the single operational record; an agent never changes it on its own.

### Owner decisions recorded on 2026-12-25

1. **Management device.** The ASUS ZenPad P01Z is the intended management device for V2. The remaining physical qualification gaps (listed below) are **accepted** for the purpose of commencing V2 development.
2. **Rollback risk.** The risk of an unexercised physical rollback is **accepted**, given the verified recovery archive and the documented recovery procedures ([RELEASE-AND-RECOVERY](RELEASE-AND-RECOVERY.md)).
3. **Baseline and commencement.** Creation of the V1 baseline tag `v1-baseline-2026-12-25` and the commencement of V2 development are **authorised**.

These decisions authorise V2 *development*. They **do not** declare the appliance concert-ready, **do not** mark any unperformed physical test as passed, and **do not** accept any Proposed ADR.

### History: why the hold existed (preserved)

On 2026-12-20 (PR 11) the owner placed a hold on all V2 implementation, benchmarking, investigation, dependencies, schemas, V2 tests, scenario promotion, releases, tags and deployments, because the V1 appliance was not yet qualified and the plan (specification, ADRs, scenarios, dependency model, investigations) was to be preserved intact rather than eroded by premature work. Its lift conditions were: (1) the management device available and qualified for its V1 display role, (2) the V1 baseline identified, the configuration backup documented and verified, and the rollback exercised or its risk explicitly accepted, and (3) the owner's explicit written approval by a reviewed change to this section. On 2026-12-25 the owner's decision made the ZenPad the management device (resolving availability) and PR 19 established the baseline, backup and recovery material.

### How each readiness condition was satisfied or accepted

| Condition | Resolution | Basis |
|---|---|---|
| Management device availability | **Satisfied** | Owner decision 2026-12-25: the ZenPad P01Z is in hand and is the management device; no separate smartphone is needed |
| Management device qualification for commencing development | **Partially evidenced; remaining gaps explicitly accepted by the owner** (decision 1) | Dated evidence in [ACCEPTANCE](ACCEPTANCE.md) M8, M8b and PR 17 (display, AOA link, dedicated mode, three-hour power run on the short cable, lifecycle, D3 fixed); open gaps are listed below and are *not* qualified |
| Identified V1 baseline | **Satisfied** | PR 19 ([RELEASE-AND-RECOVERY](RELEASE-AND-RECOVERY.md) section 1) and the annotated tag `v1-baseline-2026-12-25` on `c5f6910` (PR 20) |
| Verified configuration backup | **Satisfied**, one off-appliance copy | RELEASE-AND-RECOVERY section 3: taken on the appliance and verified on and off it; a second independent copy remains an owner action |
| Accepted rollback risk | **Explicitly accepted** (decision 2) | Rollback A to G has **NOT RUN**; the recovery archive and procedures (sections 6 to 8) are the mitigation, not evidence of a rollback |
| Explicit owner authorisation | **Given** (decision 3) | This reviewed change |

### Physical qualification boundaries that remain open

The owner's acceptance permits software development to proceed. It does not qualify any hardware configuration. These stay **unresolved** and keep their own evidence rows (ACCEPTANCE, [V2-QUALIFICATION](V2-QUALIFICATION.md)); none may be claimed as passed before dated evidence exists:

- USB data and power over the intended 2 to 10 metre distance (I12; blocked by hardware).
- Display legibility at the intended operating position.
- Long-term unpowered tablet storage.
- Battery depletion and recovery (I13).
- Sleeping-tablet behaviour at host startup.
- Physical foot controller characteristics (the spare keyboard is the only qualified HID).
- Multichannel audio interface capability (V1 qualified only the iD4 stereo path).
- Integrated rehearsal and concert qualification (V12).
- Physical rollback execution (RELEASE-AND-RECOVERY section 8, NOT RUN).
- The previously deferred Android recovery tests (ACCEPTANCE M8b: D2 ownership removal, stage G, the 3-per-minute guard hold, PIN reset).

The **manual tablet power-button requirement** is an accepted operational constraint, not a defect.

### The distinctions that stay in force

| Concept | What records it |
|---|---|
| Authorisation to begin development | This section (owner, 2026-12-25) |
| Acceptance of an architectural decision | The ADR's `Status:` line, by the owner ([V2-DECISIONS](V2-DECISIONS.md)); Proposed ADRs stay Proposed |
| Automated implementation evidence | Tests, and scenarios tagged `@status:implemented` with resolving `@test` |
| Physical hardware qualification | Dated records in ACCEPTANCE |
| Operational readiness | The owner's declaration (V12) |
| Concert readiness | The owner's separate declaration (V12) |

**Accepting an ADR is not authorisation to implement, and authorising development is not accepting an ADR.** Implementation of a capability still starts from an Accepted contract ADR and planned scenarios; if neither exists, the first task is to obtain the decision. Technology choices (audio engine, synthesis engine, plugin hosting, panning law, ML runtime, database, archive container) still require their investigation and ADR. An agent never marks a scenario implemented without a resolving test.

### V1 protection guardrails (apply to every V2 change)

- The original USB setlist workflow stays supported: root-level audio files on the stick, sorted by the existing filename rules, no manifest or display interaction needed.
- Existing V1 YAML configuration stays valid; new settings are optional with V1-equivalent defaults.
- Existing cache behaviour and storage limits are preserved (`cache.*` keys, transactional import, last-valid fallback, no import interrupts playback).
- Existing HID semantics are not broken (press edges, held-button suppression, one GO plays one cue, STOP re-arms, no wrapping, navigation ignored during playback).
- Cue Core operates independently of the management device; display or management-device failure can never interrupt playback.
- The appliance stays fully offline in normal operation; boot, recovery and reconnection never start audio.
- V2 capabilities arrive incrementally in small reviewed PRs; creative functionality never becomes an operational dependency of ordinary playback, and PERFORMANCE plays approved bytes only.
- Existing data stays recoverable across upgrades and rollback: Core, adapter and APK remain independently updatable and recoverable ([RELEASE-AND-RECOVERY](RELEASE-AND-RECOVERY.md) section 10).
- The V1 recovery baseline stays identifiable and accessible: the tag `v1-baseline-2026-12-25` must not be moved or deleted, and the recovery set must be refreshed before any change to installed code, configuration or APK.
- **No permanent V1 maintenance branch.** None is justified by a concrete maintenance need; the tag plus the independent component recovery material are the initial fallback. Create a branch from the tag only when a real V1 maintenance need arises, and record why.

### Management device and authority

The management device is the **ASUS ZenPad P01Z** (Android 5.0.2, API 21, x86), reached by the existing native Android application (`android/`) over Android Open Accessory, with no networking dependency. It is a **replaceable management peripheral, not the owner of application state**: authoritative operational state, asset storage, audio processing and creative computation belong on the OptiPlex (ADR 0016, 0017); the device provides interaction, presentation and deliberate operator commands. Any V2 change to the existing read-only communication boundary (ADR 0015, ADR 0030) requires its reviewed ADR first (ADR 0023 and 0026 are Proposed).

- **Other hardware keeps its own scope:** the physical foot pedal is a prerequisite for pedal-dependent operation (V0, capture, concert use) and the qualified four-output interface for physical multichannel playback (V6); neither may be claimed qualified before its evidence exists ([V2-QUALIFICATION](V2-QUALIFICATION.md)).
- **The dependency model below stays as it is.** Authorisation is an overarching operational decision, not a technical coupling: independent software milestones remain independent of the management device, pedal and interface exactly as the table says.

Naming: milestones **V0–V12** belong to the V2 programme; "V1 appliance" means the shipped M1–M9 product. V0 below is the remaining qualification of the V1 appliance.

### Management device (owner decision, 2026-12-25)

**The ASUS ZenPad P01Z (Android 5.0.2, API 21, x86) is the intended management device for Cue going forward, including V2.** It is no longer a temporary device pending smartphone procurement, and no separate smartphone has to be acquired before V2 can commence: hardware availability, the first hold condition's former blocker, is resolved. What remains of that condition is **qualification**, recorded as evidence in [ACCEPTANCE](ACCEPTANCE.md) and assessed in [RELEASE-AND-RECOVERY](RELEASE-AND-RECOVERY.md) section 9 (cable length, higher brightness, long storage and battery depletion are open gaps, not hardware shortages).

- **Boundary:** the ZenPad is the current target, not a permanent dependency of Cue Core. Cue behaviour stays independent of the OS, transport and device identity; a different management device remains possible by the same optional-peripheral boundary (ADR 0030).
- **Requirements for the initial V2 management application:** API 21 (Android 5.0) and x86 compatibility; the existing native Android application (`android/`, plain Java, no network, no Google dependency) and the Android Open Accessory link are the starting point, not a clean slate.
- **Not decided here:** any V2 protocol, UI or feature. The V2 ADRs (for example 0026, still Proposed) and the specification keep their status; where they say "smartphone" or "Samsung S10" they now mean the management device (see [reconciliation](specs/reconciliation.md)).
- **No V2 runtime functionality was introduced by the management-device decision itself.** (Development was authorised later the same day; see "V2 development authorisation" above.)
- **Baseline and recovery (PR 19, 2026-12-25):** the deployed V1 baseline, the first verified configuration backup, the recovery material and a per-condition readiness assessment are in [RELEASE-AND-RECOVERY](RELEASE-AND-RECOVERY.md) (sections 1 to 3 and 9) and [ACCEPTANCE](ACCEPTANCE.md) "PR 19". Rollback is not exercised; the owner accepted that risk and authorised the baseline tag `v1-baseline-2026-12-25` in PR 20.

### V1 hardware integration priorities (the V0 qualification workstream; runs in parallel with V2 development)

In this order; each is a physical qualification recorded in ACCEPTANCE, none is claimed done:

1. **Dedicated wired management-device status display** (M8, the ZenPad): the display application and presentation of the read-only status contract ([DISPLAY](DISPLAY.md)).
2. **USB power and data communication** with the management device, including sustained charging and cable length (investigations I12). *PR 17: three-hour power run passed at 35/255 on the short cable; cable length blocked by hardware; higher brightness excluded by owner decision.*
3. **Management-device lifecycle and recovery:** boot, reconnect, depletion and long storage (I13). *PR 17: reboot, sleep, off and host start observed; D3 fixed (PR 18) and accepted on two verified boots; one four-day storage observation without a battery reading; week, month and depletion pending.*
4. **Physical foot controller:** event codes, bounce, ergonomics, boot enumeration including the GRUB held-key stall.
5. **Audio interface qualification:** second-interface behaviour and any replacement interface (the four-output interface later, for V6).
6. **Remaining headless operation and rehearsal tests:** headless boot, one-hour and multi-day runs, power loss, long cables (the operator-accepted risks in ACCEPTANCE).

Running I12/I13 is physical qualification that needs the operator and the hardware; the authorisation to develop V2 does not schedule it, and none of it is claimed done.

## V2: creative and performance appliance (development authorised; ADRs remain Proposed until the owner accepts them)

**V2 development is authorised (PR 20), milestone by milestone, in the order the dependencies allow; only the V1 foundations, the logical, simulated part of the V2 controller milestone and the software part of V3 loudness normalisation are implemented (see "V1 progress", "V2 progress" and "V3 progress" below) and every other milestone has not started.** Source: [specification](specs/creative-performance-appliance.md) §14, reconciled with the milestones above and the actual technical dependencies. IDs **V0–V12** avoid colliding with M1–M9. Decisions are Proposed ([V2-DECISIONS](V2-DECISIONS.md)) unless Accepted; V1, the simulated part of V2 and the software part of V3 are the only V2 milestones started and none may weaken a V1 guarantee.

This is a **dependency model, not a waterfall**. A milestone may start as soon as its own prerequisites hold; independent milestones and investigations run in parallel. `tests/test_v2_features.py` checks that dependencies exist, are acyclic, that hardware-free milestones have no hardware gate, and the mandatory constraints below.

**Separation of concerns.** A *contract* (behaviour, testable with fixtures, simulated adapters and reference implementations) is accepted and implemented without hardware. *Technology choice* and *physical qualification* are separate columns and never gate a contract. Qualification remains mandatory before any hardware configuration is called supported, and operational readiness is the owner's separate declaration.

| ID | Milestone | Purpose | Scope / exclusions | Depends on | Contract ADRs | Gating investigations | Scenarios | Evidence | Hardware to progress | Physical qualification (separate) | Performance and compatibility |
|---|---|---|---|---|---|---|---|---|---|---|---|
| V0 | Remaining V1 qualification | Close operator-accepted M7A risks | Pedal events and boot stall, second interface, long cables, headless boot, soak, power loss; no software features | none | none | none | `cue.feature` (implemented) | `docs/ACCEPTANCE.md` rows | Pedal, OptiPlex, interfaces | Itself | Independent workstream; runs in parallel with everything |
| V1 | Domain model and operational contracts | Song, setlist, library, cue, layer and asset identity; legacy adapter (one-cue song per file); manifest schema; mode mechanism (PERFORMANCE first), command and state simulation | No playback change; no persistence of creative data; layer and asset identity must stay compatible with stable musical-layer identity and later editable arrangements (data-model compatibility only: no instrument library, renderer, layer editing or creative UI); identities and version references must also stay compatible with stable creative session, cue-slot, capture and take identities and with review of retained versions (no session persistence, capture or rendering) | none | 0016 0017 0018 0034 | none | appliance-modes, composite-cues, songs-and-setlists | Equivalence tests over every existing cue behaviour; state-machine tests with simulated commands and the keyboard adapter | None | Pedal feel (P03) | Legacy suite unchanged; schema is a new compatibility surface |
| V2 | Transport-independent controller protocol and configuration | Typed messages, command admission, sessions, revisions, reconnection, staged YAML settings, deterministic diagnostic codes; semantic session, capture, generation and audition command contracts (admission matrix, spec §10.4) | Simulated controller only; no real transport; no network | V1 | 0023 | none | controller-and-configuration, creative-sessions (semantic commands), review-and-audition (semantic commands) | Protocol, admission, session and race tests; config rollback tests | None | Phone transport (V11) | v1 status untouched; GO and STOP independent of the controller |
| V3 | Loudness analysis and attenuation-only normalisation | Offline LUFS/true-peak measurement and never-amplifying gain recorded per asset | Opt-in; unity stays default; pinning into published builds integrates after V4 (software implemented 2026-12-26, in review; see "V3 progress") | V1 | 0022 | I11 | audio-routing | Known-wave fixtures; ADR 0003 default test unchanged | None | Listening comparison with FOH | Import stays bounded; measurement deferred while playing |
| V4 | Asset management, storage protection, transactional publishing, and setlist export, archival and restoration (V4.1 merged; V4.2 software implemented in review; V4.3 not started; see "V4 progress") | One admission policy including the USB cache, protection, immutable publication, activation, rollback, recovery; transactional export to a separate backup device, revision-aware backup evidence, explicit archival and silent restore (spec §11.4), complete before durable creative material accumulates; storage, retention and protection rules for factory instruments (separate budget: target 5–8 GiB, ceiling 10 GiB, AI models separate) and independently retained layer stems; retention, admission, recovery and backup contracts for creative session material and reviewable assets (A92); retention and backup of provisional draft material (A100) | Existing USB cache, `cache.*` keys and the read-only root-only stick workflow unchanged; no creative content yet; no instrument installed; persistent activation only when every ADR 0020 precondition holds; archive container chosen only after I17 | V1 | 0020 0017 0031 | I15 I17 | assets-and-storage, backup-and-archival, creative-sessions (storage, recovery, backup), review-and-audition (reviewable asset retention) | Fault injection and stress with simulated storage (A21-A23), A06; export, restore, archival and freshness on fixtures and simulated media (A39-A55) | None | Power loss and ENOSPC on the OptiPlex SSD; real removable-media export, removal and clean-instance restore (A42, A46) | Routine manual cleanup never required; 128 GB SSD; export never writes the import stick or blocks performance |
| V5 | Composite cue scheduling and simulated playback | Layers, offsets, loops, intro-loop-outro, release and stop policy on one sample-frame timeline; refusal of unsupported routing; simulated preview of authored cue behaviour (A98); provides the scheduling semantics that authored creative preview reuses at checkpoint IC1 (no dependency on V7) | Simulated engine and immutable fixtures; **no persistent show activation** (needs V4); no physical multichannel | V1 | 0019 0018 | none | composite-cues, audio-routing, review-and-audition (simulated preview) | Simulated-engine tests (A08-A11 simulated parts) | None | Physical rows A07, A10, A12 (V6) | USB-only mpv path unchanged |
| V6 | Physical multichannel playback integration | Backend selection and device profile on a real four-output interface | Implements the ADR 0019 contract on hardware; keeps the mpv path until parity | V5 | 0029 | none | audio-routing (hardware) | I01-I05 evidence; A07, A11, A12, A35 | Four-output interface, OptiPlex | Itself | Two behaviour contracts must stay equal |
| V7 | Audio input capture and initial offline generation | Bounded capture from one DI or an asset, offline analysis, one basic instrument, manual recipes; foundational manual musical context (song profile, observed pitch collections, no assumed scale) and independently rendered, selectively regenerable layers; planned and exploratory creative sessions with multiple takes, explicit capture progression, immediate and deferred rendering policies and bounded job execution; session review through reference or simulated interfaces; persistent review and basic audition of retained creative material; provisional song drafts in CREATIVE (ADR 0034); foreground-only STOP semantics with explicit job cancellation; explicit stereo audition route; direct listening that needs no V5 scheduler (authored preview arrives at checkpoint IC1) | CREATIVE only; no AI; no live generation; fixtures stand in for capture hardware; no full instrument library | V1 V4 | 0024 0025 0016 | I06 I21 I22 I26 | creative-workflow, layer-editing, musical-context, creative-sessions, review-and-audition | Fixture tests (A16, A17, A62 to A66, A69 to A71, A82; A63 foundational) (also A86 to A94, A96, A97, A99) (also A100, A102, A103) | None | A15 on isolated rehearsal sends; OptiPlex isolation (I14) before heavy workloads | Workers isolated; PERFORMANCE unchanged |
| V8 | Basic instruments, effects and static stereo rendering | Curated sampled and synthesised palette (piano, trumpet, cello and the free factory library; static synthesis profiles through the engine-independent registry and, for production use, the one engine selected after qualification; static profiles carry only their preset's intrinsic modulation and timbral evolution), basic effects, static placement, balance and width rendered into assets; practical layer-refinement workflow (disable, lock, replace, regenerate, compare); creative sessions extended with qualified instruments and synthesis profiles; audition of layers, instruments and profiles | No movement or stereo effects; advanced processing is V9; no paid instrument; no programmable evolution or automation (V9); sampler and synthesiser engine are selected only by their own technology ADRs, after candidate investigation (I18, I20, I23, I25, in isolation) and temporary operator-run OptiPlex evaluation (I19, I24); catalogue, registry, layer model, versioning and admission work against fixtures and a fake renderer and do not wait for either (see "V8 gates by purpose"); nothing is provisioned for production before selection (spec §8.9) | V7 | 0021 0033 | I08 I25 (contract part) | stereo-spatialization (static scenarios), instrument-library, synthesis-palette, layer-editing, musical-context, creative-sessions (instrument and profile choices), review-and-audition (layer and profile audition) | Per-channel render analysis (A33, A35); fixture instruments, fake renderer and fake engine (A56 to A60, A74 to A77, A79 to A80, A84, A85; extends A62 to A64, A69 to A71) | None (contract and fixture work; real-engine integration follows its technology ADR, spec §8.9) | Listening on the PA (A35, A38); physical provisioning and band audition on the OptiPlex (A61); sampler and synthesis engine resource isolation (I19, I24); audition of the atmospheric categories (A81) | Asset size within creative budgets |
| V9 | Expanded recipes, movement and stereo effects | Bounded movement, delay and reverb, ping-pong, loop-seam and release continuity, mono and phase validation; extended layer processing and expressive and harmonic-strategy capability for the instruments; programmable evolution of synthesis profiles (parameter automation, bounded modulation and movement over time, pitch instability, tension, density, gradual stereo movement) and extended harmonic strategies (interval following, tonal anchoring, controlled dissonance); spatial and extended-layer audition | Offline rendering only; nothing live; V8 does not depend on it | V8 | 0028 | I09 I10 I11 I25 | stereo-spatialization (movement, validation), synthesis-palette (programmable evolution), musical-context (extended strategies), review-and-audition (spatial audition) | A34, A37 on fixtures; extends A71, A76 | None | A38 in the room | Per-channel and combined peak validation |
| V10 | Local AI interpretation of creative and spatial intent | Constrained structured output to validated recipes, including context-aware and selective layer refinement through the same validated draft commands and translation of intent into validated synthesis profiles; manual workflow unchanged; optional interpretation and refinement of creative intent at song, cue and layer level | Scripted fake model for development; model and runtime unchosen; AI never activates or publishes | V7 V8 | 0027 | none | creative-workflow, stereo-spatialization (AI), synthesis-palette (AI), layer-editing (AI), musical-context (AI), creative-sessions (AI) | Corpus and adversarial tests with a fake model (A18, A28, A64, A73, A78; A82 AI parts) | None | I16 model benchmark on the OptiPlex | Disabling the model leaves a published show identical |
| V11 | Management device (ZenPad) application | Real transport and the existing native Android application and AOA link extended against the V2 protocol, including the creative operator controls (instrument arrangement, musical context, instrument storage; spec §10.4); API 21 and x86 compatibility are requirements of the initial application; session preparation, capture view and review workflows (spec §10.4) | Not a prerequisite for any other milestone | V2 | 0026 | none | controller-and-configuration (hardware), layer-editing (hardware), creative-sessions (hardware), review-and-audition (hardware) | A26, A27, A72 (A83 is owned by V2), A95 | ASUS ZenPad P01Z (API 21, x86), cables | Itself (I12, I13) | Management-device failure never affects playback |
| V12 | Integrated rehearsal and concert qualification | End-to-end workflow on the full rig; requires checkpoint IC1 complete | Owner approval of each supported configuration | V0 V6 V9 V10 V11 | none | none | all hardware scenarios | A30-A32, A61, A71, A81; multi-cue rehearsal session (A30, A93, A99); A101 | Everything | Itself | Only here may a configuration be called stage-ready |

### V8 gates by purpose

The investigations that concern V8 are classified by what they gate. Only the first tier is a gate of the milestone's contract work (the "Gating investigations" column); the others are gates of the technology decision and of production use, are not prerequisites of contract development, and are neither removed nor weakened. Hardware evidence (I19, I24) is never a gate of contract work.

| Tier | Work | Needs | Investigations |
|---|---|---|---|
| Contract and fixture-based development | Instrument capability catalogue, synthesis profile registry, profile and dependency versioning, unified layer model, capability validation, provisioning and storage-admission contracts, fake renderer and synthesiser adapters, behavioural contract tests | Accepted contract ADRs; no candidate investigation, engine selection or hardware | I25 (contract part), I08; I20 (contract part: catalogue fields, provisioning method) |
| Real-engine integration | Connecting a real sampler or renderer and a real synthesiser engine | Candidate investigations, temporary hardware qualification evidence and an Accepted technology ADR for each | I18, I23, I20 (per candidate), I25 (candidate part); hardware evidence I19, I24 |
| Production provisioning and qualification | Installing the selected, qualified engine and approved assets and qualifying them on the appliance | The selected and qualified engine, approved assets and the documented installation and recovery mechanism | A61, A81, A84 (physical record) |

### Acceptance-row ownership for the instrument, layer, synthesis, musical-context, session and review rows (A56 to A106)

Each row has one software contract owner (fixtures and fake renderer or engine; never hardware) and, separately, the physical or musical evidence that qualifies it. A milestone may extend a row earlier milestones own; none requires a later milestone (checked by `tests/test_v2_features.py`).

| Acceptance row | Subject | Software contract owner | Extended by | Physical or musical evidence (separate) |
|---|---|---|---|---|
| A56 | Offline, versioned, idempotent instrument provisioning | V8 | | A61 provisioning on the OptiPlex (V8 qualification) |
| A57 | Missing or incompatible instrument reported, no substitution | V8 | | |
| A58 | Instrument installation refused by storage admission | V4 | V8 (applied to instruments) | Power-loss and ENOSPC (A21, A22) |
| A59 | Performance independent of instruments; removal consequences | V8 | | Physical reboot (A20) |
| A60 | Capabilities constrain recipes | V8 | | |
| A61 | Instrument qualification: loading, rendering, resources, licence, audition | V8 | | OptiPlex and band audition (V8 qualification, V12 final) |
| A62 | Disable, re-enable, remove reference non-destructively | V7 | | |
| A63 | Add and selectively regenerate layers, byte reuse, change classes | V7 | V8 (instruments and profiles) | |
| A64 | Locked layers survive regeneration | V7 | V10 (AI-assisted) | |
| A65 | Compare, revert, cancel and failure keep the draft | V7 | | |
| A66 | Editing a published cue makes a draft; refused in PERFORMANCE | V7 | | |
| A67 | Cleanup preserves stems and factory assets | V4 | V8 | |
| A68 | Full and performance backup and restore with layers and stems | V4 | V7 (real layers), V8 (instrument identity) | Clean-instance restore (A46) |
| A69 | No assumed scale from single pitch or power chord | V7 | | Rehearsal captures later |
| A70 | Ambiguity, chromatic collections, scale constraint, operator override | V7 | | |
| A71 | Per-passage contexts, per-layer strategies, silence, manual without AI | V7 | V9 (extended strategies) | Band acceptance (V12) |
| A72 | Management device creative controls | V11 | | ZenPad (V11) |
| A73 | Constrained AI layer-change requests | V10 | | |
| A74 | Synthesiser engine qualification (candidate, then selection) | V8 | | I24 on the OptiPlex (technology evidence) |
| A75 | Engine-independent profile registry | V8 | | |
| A76 | Bounded evolution and restraint | V8 (intrinsic evolution, bounds) | V9 (programmable evolution) | Listening (A81) |
| A77 | One layer model for sampled and synthesised layers, reproducibility record | V8 | | |
| A78 | Intent to validated profiles | V10 | | |
| A79 | Synthesis assets as a managed category (storage admission and protection: V4, A58, A67) | V8 | | |
| A80 | Performance independent of engine; failure isolation; independent buses | V8 | | Physical routing (A35, V6, V12) |
| A81 | Engine resources and atmospheric audition | V8 | | OptiPlex and band audition (V8 qualification, V12 final) |
| A82 | Context precedence and context change | V7 | V10 (AI) | |
| A83 | Operation admission matrix | V2 | each capability's milestone enforces its rows | |
| A84 | Candidate to available lifecycle | V8 | | Temporary OptiPlex evaluation record |
| A85 | Profile and dependency versioning | V8 | | |
| A86 | Creative Session, cue slot, capture and take concepts reconciled with the domain model | V7 | | V1 keeps identities compatible |
| A87 | Planned capture progression, sequential arming, no wrap, repeat a slot | V7 | | Physical pedal (A93) |
| A88 | Exploratory capture, temporary labels over stable identities, preserved takes | V7 | | |
| A89 | Song, cue and layer intent inheritance without silent edits | V7 | V10 (AI interpretation) | |
| A90 | Immediate and deferred rendering policies, pending configuration, subset generation | V7 | | |
| A91 | Bounded jobs, start conditions, contextual STOP, cancellation, failure isolation | V7 | | Isolation under load (A28, I27) |
| A92 | Session limits, recovery without resumption, backup of session material | V4 | V7 (real sessions) | Power loss (A21); clean-instance restore (A46) |
| A93 | Foot controller contract for capture and audition | V7 | | Physical pedal and cable pull (V12, I27) |
| A94 | Session completion publishes nothing; final order explicit; PERFORMANCE independent | V7 | | Physical reboot (A20) |
| A95 | Management device session preparation, capture view and review | V11 | | ZenPad (V11) |
| A96 | Persistent review of retained material independent of sessions, inputs, stick, AI, engines | V7 | | |
| A97 | Listening perspectives, solo and mute without stored changes | V7 | V8 (instruments, layers and profiles), V9 (spatial) | |
| A98 | Authored cue preview in the simulated engine, audition level and bus routing | V5 | | Physical routing (A35, V6, V12) |
| A99 | Audition and review admission, safety and return to the performance selection | V7 | | Physical interface (A35) |
| A100 | Provisional song drafts developed in CREATIVE; publication only in MANAGEMENT (OD-01, ADR 0034) | V7 | | Retention and backup of draft material is owned by V4 (A92) |
| A101 | Authored creative cue preview on the V5 scheduling semantics, integrated at checkpoint IC1 (OD-02) | V5 | V7 (creative arrangements, via IC1) | Physical routing (A35, V6, V12) |
| A102 | Foreground-only STOP and explicit background and pending job cancellation (OD-03) | V7 | | Physical pedal (A93, V12, I27) |
| A103 | Explicit stereo audition route and temporary stereo composite preview; strict performance boundary (OD-04) | V7 | V9 (spatial audition) | Physical stereo-only interface (A35, I27, V12) |
| A104 | Storage indicator: measured-capacity health at 85 % and 95 %, reserve-first criticality, UNKNOWN when stale, read-only in every mode, never interrupts audio | V4 (V4.1) | V11 (display) | ZenPad display (V11) |
| A105 | Operator-facing storage management: entities, protection, physical reclaimable bytes, revalidated and confirmed reclamation | V4 (V4.1 contract, V4.3 capability) | V11 | ZenPad storage screen (V11) |
| A106 | Post-backup review: optional, dismissable, no deletion, no eligibility from a failed backup, profile coverage, doubled confirmation retained | V4 (V4.1 contract, V4.3 export) | V11 | Real removable media (A42, A46) |

### V1 progress (domain model and operational contracts)

**Status: foundations implemented as logical contracts and simulation, in review (first V2 PR, 2026-12-26).** Details and boundaries: [DOMAIN-MODEL](DOMAIN-MODEL.md). Implemented: the immutable library, song, draft, revision, setlist, cue, layer, asset and build model (ADR 0017, 0034); a logical manifest with validation; the legacy USB adapter proved against the real discovery; USB-only versus prepared-show profile contracts and reconciliation outcomes on fixtures; the mode mechanism with PERFORMANCE the only enabled mode (ADR 0016); and a simulated prepared-cue state contract proved identical to the deployed engine for legacy cues (ADR 0018). Not implemented: persistence, prepared-show activation, any creative entity, scheduling or audio. Implemented domain contracts do not mean implemented creative functionality, persistent prepared shows, physical composite playback or concert readiness; the planned scenarios they lay foundations for stay planned. After review PR #24 was strengthened: strict type-safe manifest validation with deep immutability, pinned-build integrity on serialisation, readiness judged on the real dependency closure, a normalised mode boundary and an acknowledged hard abort in the prepared-cue simulation; repeated song references in a setlist are allowed. The playback backend, YAML configuration, HID mapping, deployment and recovery baseline are unchanged. Durable choices (identifier scheme, digest algorithm, manifest serialisation) remain undecided and are listed in DOMAIN-MODEL for the owner.

### V2 progress (transport-independent controller protocol and configuration)

**Status: logical contract and simulation implemented, in review (second V2 PR, 2026-12-26). ADR 0023 was Accepted by the owner on 2026-12-26** ([ADR 0023](adr/0023-controller-protocol.md), [V2-DECISIONS](V2-DECISIONS.md)). Details and boundaries: [CONTROLLER-PROTOCOL](CONTROLLER-PROTOCOL.md), [CONFIGURATION-CONTRACT](CONFIGURATION-CONTRACT.md). Implemented, as an in-process simulation with fake capabilities in front of the one `CueApp`: a separately versioned logical protocol (envelope, response, snapshot) with bounded validation of untrusted messages; sessions, per-session ordering, duplicate and replay protection, control-epoch and revision checks, two-step confirmation; one machine-readable admission representation of the specification's operation matrix, enforced by the appliance and mirrored by the snapshot; a stable reason-code registry and diagnostic sanitation; receiver-side snapshot freshness and bounded, conflating delivery; foreground-only STOP, explicit job cancellation and audition-route admission against fake capabilities; and a staged, validated, atomic, reversible YAML configuration service exercised on isolated temporary files. Two additive hooks were added to `CueApp` (an injectable `ModeState` and `atomically`, plus a quiescence hook on `request_mode`); the deployed appliance never uses them and its behaviour is unchanged. **Not implemented:** any wire encoding or transport (V11, ADR 0026, which stays Proposed), any real creative, capture, generation, audition, instrument or storage capability (every such operation reports `unavailable` on the deployed appliance), enablement of CREATIVE or MANAGEMENT, activation of the configuration service on the installed appliance, pairing or authentication technology, and any ZenPad change. Passing simulations are not hardware evidence: A26 and A27 on the real cable and the ZenPad stay unperformed, and the ZenPad is not thereby a management application. Foreground STOP and job cancellation (OD-03), audition-route admission (OD-04) and the matrix (A83) are proven only as admission contracts against fakes. **Independent review remediation (PR 25, F01 to F07):** request reservation is separated from admission (a reserved request that is not admitted never executes; superseded requests are refused), configuration changes and other idle-only work are admitted transactions registered with the arbitration boundary and verified after failure, snapshot streams are established by the connection and validated and owned by the receiver, domain revisions and single-use confirmations are exposed and enforced, and no slow capability, quiescence or file step runs under the arbitration lock. Still simulation only; the claims above about hardware and the ZenPad are unchanged. **Second review remediation (F08 to F12):** a creative foreground operation (capture, audition, qualified or explicitly selected foreground generation; never a background or pending job) makes the appliance not safely idle and refuses every mode change, at the appliance as well as at the protocol; conflicting delayed operations on the same simulated state are resolved by order of admission, the later-admitted winning and an earlier result being reported `OPERATION_SUPERSEDED`; an admitted configuration transaction pins its exact validated proposal at admission, so a disconnect cannot take it away; nested snapshot structure is validated completely; and session organisation (planned, exploratory) and rendering policy (immediate, deferred) are independent. Simulation only; no real creative capability and no ADR acceptance.

### V3 progress (loudness analysis and attenuation-only normalisation)

**Status: software implemented, in review (third V2 PR, 2026-12-26). ADR 0022 was Accepted by the owner on 2026-12-26** ([ADR 0022](adr/0022-attenuation-only-loudness-normalisation.md), [V2-DECISIONS](V2-DECISIONS.md)). Details: [LOUDNESS](LOUDNESS.md), [INVESTIGATIONS-I11](INVESTIGATIONS-I11.md) (loudness and true-peak part only). Implemented: an optional YAML `normalization` policy (disabled by default; omitted means unity); offline measurement of integrated loudness and true peak with the existing ffmpeg, bounded, one at a time and given up when playback starts; a typed measurement outcome model without numeric placeholders; a gain rule that never amplifies; per-content records inside the cache; activation refused when an enabled policy cannot be satisfied; one `--volume-gain` per playback session through the existing mpv backend; a read-only `inspect.normalization` controller operation, diagnostics, and the three managed settings. `cue.status` v1 is unchanged. **Not implemented / not decided:** publication and pinning of gains in builds (V4, ADR 0020), composite bus budgets, multichannel, any ZenPad change. The technology selection is ADR 0035 and stays **Proposed**. **NOT RUN:** the A13 listening qualification, the gain path through ALSA and the USB interface on the OptiPlex, measurement time on the OptiPlex, and the operator rehearsal procedure in LOUDNESS. Nothing was deployed and the V1 baseline tag is untouched; PERFORMANCE remains the only enabled mode.

### V4 progress (storage management, persistence and publishing)

**Status: V4 is NOT complete. V4.1 (the first of three increments) is merged (PR 27); V4.2 is software implemented, in review (2026-12-26); V4.3 is not started. Owner decision (V4 prompt, 2026-12-26): ADR 0020, ADR 0031 and ADR 0035 Accepted as contracts / a software architecture decision; ADR 0037 and ADR 0036 Accepted at the PR 27 reviews (archive and persistence architectures only; exact schema undecided)** ([V2-DECISIONS](V2-DECISIONS.md)); ADR 0017 and 0022 stay Accepted. Not accepted: an exact persistence schema (ADR 0036 fixes the architecture only), a migration mechanism, runtime dependency, migration mechanism, category budget other than the existing V1 cache limits and the display thresholds, hardware qualification or deployment.

- **V4.1 (this increment):** shared storage accounting and admission and the health computation with the 85 % and 95 % thresholds (`cue/storage/`, [STORAGE](STORAGE.md)); the USB cache moved onto the one shared limit rule with no behaviour change; the logical operator-facing storage view, reclamation review, revalidation and post-backup review contract over a simulated inventory; read-only controller inspections (`inspect.storage` extended, three more) and simulated, `unavailable`-by-default `storage.archive` and `storage.remove`; spec §11.5 and A104 to A106; investigations I15 and I17 (software parts) with Proposed [ADR 0036](adr/0036-durable-asset-and-metadata-persistence.md) and [ADR 0037](adr/0037-portable-directory-archive.md). Evidence: [I15](INVESTIGATIONS-I15.md), [I17](INVESTIGATIONS-I17.md).
- **V4.2 (software implemented, in review; `cue/store/`, [STORAGE](STORAGE.md) "Durable store"; ADR 0036 Accepted, detailed schema = owner-authorised design pending independent review):** content-addressed immutable assets, an atomically committed catalog (format 1, the existing logical manifest reused), immutable published builds with pinned normalisation gains and provenance, a separate atomic active/previous selection, idle-only activation and rollback, explicit pending intents, idempotent recovery, derived retention roots and conservative collection, integration with the one shared storage authority and the PR 27 recheck gap closed; real child-process death at every boundary and ENOSPC at every write (A20 to A22 software parts). **PR 28 remediation (independent review F01 to F06, same format 1):** commit-point versus confirmed-durability semantics and reconciliation of uncertain commits, recovery that validates every retention root before deleting, peak storage admission, non-destructive library transitions, one retention graph for management and collection, and playback readiness separate from format support (`docs/STORAGE.md`, "PR 28 remediation"). **Second remediation:** post-commit housekeeping structurally separated from the transaction, uncertainty that survives a restart, unexplained manifests treated as retention uncertainty, repair admission by measured allocation, shared-content damage propagated to every dependent build, and an unconfirmed selection not performance-ready (`docs/STORAGE.md`, "PR 28 second remediation"). **Final remediation:** recovery accounts for every pending intent, admission follows discovered content identity, and every integrity observation propagates to all dependent builds (`docs/STORAGE.md`, "PR 28 final remediation"). **PR 28 closure:** every reservation of a failed transaction is settled and retained repairs stay accounted under their category; object-layer integrity observations withdraw preparation before any repair is attempted ("PR 28 closure"). **Not done / unavailable:** no controller operation for publish, activate or rollback (ADR 0023 has none), no runtime wiring on the appliance, persistent playback disabled (V5 composite scheduling, ADR 0020 preconditions, audio qualification), no V4.3 operation, no hardware evidence.
- **V4.3 (not started; ADR 0037 is Accepted (2026-12-26); needs V4.2 merged):** actual export and backup, verification and receipts, restore, explicit archival and reclamation, the post-backup workflow, full storage-management capability integration, end-to-end round trip and recovery tests (A39 to A55, A106).
- **Still NOT RUN and outside every increment's software evidence:** power-loss and ENOSPC on the OptiPlex SSD (A21, A22), real removable media and clean-instance restore (A42, A46), the ZenPad storage screen (V11), ADR 0035's hardware gain path and A13 listening. The PR 27 review (2026-12-26) found and this PR corrected: the doubled confirmation is now owned by the appliance (F01), the ledger accounts for committed writes the filesystem reading does not yet show (F02), reclaimable and backed-up figures come from one eligibility rule (F03), and ADR 0036 and I15 were corrected to derive retention from every root (F04). One PR is open at a time.

### Integration checkpoints

Owner decision OD-02 (2026-12-25). Foundational milestones stay independent: V5 depends on V1 only and V7 on V1 and V4, and neither depends on the other. A checkpoint is a small, reviewed integration step that depends on **specific contracts** of two milestones; it is not a milestone, adds no edge to the milestone dependency graph and gates no foundational work.

| Checkpoint | Requires | Delivers | Acceptance row | Must complete before |
|---|---|---|---|---|
| IC1 Authored creative cue preview | V5 scheduling contract (layer timing, delayed starts, loops, sustained playback, intro-loop-release, gain and routing, termination and advancement, simulated authored preview: A08 to A11 simulated parts, A98) and V7 creative arrangement availability (draft cues with layers, A97) | Preview of a draft arrangement through the same scheduling semantics as PERFORMANCE (no second scheduler), without publication and without changing the selected build, armed cue, setlist position or published assets | A101 | Integrated V12 qualification, and before the complete authored cue review workflow is described as supported |

IC1 is software simulation only: physical output integration (V6) and hardware qualification (V12) remain separate rows. V7 delivers direct listening, layer audition and basic composite listening without IC1.

### Mandatory dependency constraints

- The physical pedal never blocks domain modelling (V1) or command simulation; keyboard emulation exists.
- The management device (V11) blocks nothing; V2 is developed against a simulated controller.
- Local AI feasibility (V10, I16) blocks no manual creative workflow (V7, V8, V9).
- Four-channel hardware (V6) blocks no simulated composite scheduling (V5), storage, capture or rendering.
- Advanced stereo processing (V9) blocks no basic stereo rendering (V8).
- Persistent prepared-show activation requires V4 (protected, validated, transactionally published assets). Simulated composite playback (V5) uses immutable fixtures. A composite show can be activated persistently only after both V4 and V5 are done.
- Loudness analysis (V3) is independent; gains pinned to published builds integrate with the V4 publication contract when it exists.
- The shared storage policy treats the USB cache as one of its categories; existing cache behaviour is preserved.
- Export, archival and restoration (V4) are delivered with asset management and precede any milestone that retains durable creative material (V7 onward depend on V4); no ordinary import stick is ever written.
- Physical qualification stays mandatory before a hardware configuration is called supported (V0, V6, V11, V12).

### Independence between components (dependency model only; not authorisation to start)

| Can progress without | Milestones |
|---|---|
| Physical pedal | V1-V5, V7-V10 (keyboard emulation as today); V12 needs it |
| ASUS ZenPad P01Z (management device) | V1-V10 entirely; V11 can prototype against the simulated controller of V2 |
| Four-output interface | V1-V5 and V7-V10 including simulated composite scheduling; V6 and the physical rows need it |
| Rehearsal space | V1-V6, V7 and V8 on fixtures, V9 rendering, V10; only A15, A30, A38 and V12 need it |
| OptiPlex access | V1-V5 and V8-V10 in the devcontainer; V0, V6, V11, V12 and isolation, power-loss and model benchmarks need it |

### First V2 software milestone

**Confirmed starting point: V1 (domain model and operational contracts).** It still has no prerequisites in the dependency model, needs no hardware, and its contract ADRs 0016, 0017 and 0018 are Accepted (2026-12-20). Software investigations (I06, I08 to I11, I15) and V3 are independent and may run in parallel, one PR at a time, once the owner directs them.

Recommended scope of the first implementation PR (an in-memory domain model plus a legacy adapter, with the Accepted ADRs and the planned scenarios "Mode changes are explicit, idle-only and never start audio" and "Profile selection between USB-only and prepared show is explicit and idle-only" of `features/v2/appliance-modes.feature` as the starting contract, and equivalence tests proving every existing cue behaviour unchanged). Not in it: persistence of creative data, a serialised manifest, composite scheduling, worker isolation, any transport or UI.

**Prerequisite decisions that still need the owner** (none blocks the scope above; each blocks the work named):

| Decision | Blocks | Why |
|---|---|---|
| Whether a serialised manifest schema is in V1 scope or waits for ADR 0020 and I15 | The "manifest schema" part of V1 | ADR 0017 fixes the model, but the persisted form and its compatibility surface belong to storage ADR 0020 (Proposed) |
| ADR 0025 (workload isolation), Proposed | The scenarios "A creative worker cannot enter or affect PERFORMANCE" and "Playback is unaffected when every creative and AI worker is absent or crashed" | They are `@status:planned` against a Proposed ADR and need acceptance before implementation |
| ADR 0019 (buses and composite scheduling), Proposed | Layer and offset scenarios of `composite-cues.feature` (V5) | V1 may model layers as data only if the owner accepts it; scheduling is V5 |
| ADR 0026 (transport), Proposed; ADR 0023 (controller protocol) Accepted 2026-12-26 | Any physical transport or change to the read-only display boundary (V11) | The logical protocol is accepted and simulated; the display boundary and any physical transport change only after ADR 0026 |

Until each of those is accepted by the owner, the dependent scenarios stay `planned` or `proposed` and nothing implements them.
