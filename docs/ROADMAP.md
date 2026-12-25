# Roadmap

1. Foundation: agreed architecture, requirements, state model and tests.
2. First vertical slice (M1; software implemented, audible ALSA output on the OptiPlex confirmed by the owner, remaining acceptance steps tracked in `docs/ACCEPTANCE.md`): explicit local directory, terminal commands via SSH, mpv/ALSA adapter, explicit audio device, real WAV playback. Validate stop/end/error semantics and startup silence on Dell.
3. USB import (M2; software implemented, physical acceptance pending per `docs/ACCEPTANCE.md`): transactional bounded cache, validated audio, read-only removable media discovery, idle-only activation and fault injection.
4. HID (M3; software implemented, physical acceptance pending per `docs/ACCEPTANCE.md`): evdev selection by configured identity, press-edge mapping to GO/STOP/NEXT/PREVIOUS, repeat/held-button suppression, reconnect and resynchronisation safety, narrow udev permissions; spare-keyboard test then real pedal. Rehearsal navigation (RESET, PREVIOUS from COMPLETE), automatic idle-time setlist activation and an optional long-press RESET gesture remove the need for a terminal in normal operation.
5. Appliance lifecycle (M4; software implemented, physical acceptance per `docs/ACCEPTANCE.md`): headless mode, unprivileged systemd service, installer, automatic USB audio interface selection, power-button shutdown, offline operation, diagnostics and `docs/QUICKSTART.md`.
6. Operational status (M5; software implemented, physical acceptance per `docs/ACCEPTANCE.md`): versioned read-only status file in `/run/cue`, terminal reference dashboard, readiness and freshness model, visible failed imports, fixtures and `docs/DISPLAY.md` for a future USB display (ADR 0015). No display hardware or transport is part of M5.
7. Appliance qualification (M7A; partially complete, 2026-12-19): deployment of `a37908f`, M2 and M3 behaviour with the spare keyboard, the iD4, M5 status, three offline cold boots and USB import and cache scenarios were executed on the OptiPlex; remaining tests are recorded as operator-accepted risk or blocked by hardware in `docs/ACCEPTANCE.md`. Two inherited defects were corrected (indeterminate ALSA reads, managed controller udev rule).
8. Physical display integration (M8; **software implemented in PR 12 (ADR 0030); physical validation PARTIAL (2026-12-20: app, AOA, rendering, live status and HID following verified on the ZenPad; defect D1, recovery after some cable pulls, fixed and retested on the tablet; other rows still NOT RUN)**; first priority of the V1 hardware work during the V2 hold, see below): an optional independent USB adapter (`cue.display`, Android Open Accessory), a native Android display app (`android/`; current candidate an ASUS ZenPad P01Z, not a permanent requirement), an operator runbook ([DISPLAY-HARDWARE-VALIDATION](DISPLAY-HARDWARE-VALIDATION.md)) and ACCEPTANCE M8 rows. Hardware results and open defects: ACCEPTANCE M8. Dedicated-device provisioning (Device Owner, kiosk, maintenance PIN, reversible hiding; PR 16, [ADR 0032](adr/0032-dedicated-android-display-device.md), [DISPLAY-PROVISIONING](DISPLAY-PROVISIONING.md)) is implemented and was exercised on the ZenPad on 2026-12-20 (ownership removal and operation without ADB not run; ACCEPTANCE M8b). PR 17 (2026-12-21, 2026-12-25) then qualified USB power for a three-hour rehearsal-like run at a locked brightness of 35/255 and the tablet and host lifecycle on the short cable (ACCEPTANCE "PR 17"): a tablet that is off needs its power button, and **defect D3 (the display does not always reconnect after a host start because the kernel renumbers the USB buses) is open and not fixed**. Cable reach is blocked by hardware, higher brightness is excluded by owner decision, week and month storage, depletion and mounting remain unqualified, and the milestone is **not complete**.
9. Stage qualification (V1, unfinished; tracked as V0 below): extended USB cable, feedback/display, level and noise checks, effects bypass, rack integration and rehearsal stress testing.

Do not purchase hardware to complete milestones 1–2. Do not declare stage-ready until hardware and failure tests pass.

## V2 implementation hold (owner decision)

**Status: V2 IMPLEMENTATION HOLD IS IN FORCE.** The owner has postponed all V2 implementation until the necessary physical hardware is available, in the first place the dedicated smartphone. The V2 specification, ADRs, scenarios, dependency model and investigation register are preserved as the plan; nothing is discarded.

- **Accepting an ADR is not authorisation to implement.** ADRs 0016, 0017 and 0018 are Accepted (2026-12-20); that records a decision, it does not lift the hold. Authorisation is a separate, explicit owner act.
- **While the hold is in force, nothing for V2 is implemented or investigated:** no V2 runtime code, schema or tests of V2 behaviour, no experimental dependencies, no investigations from [INVESTIGATIONS](INVESTIGATIONS.md), no scenario promoted to `implemented`, no release, tag, deployment or change to the appliance. Allowed: correcting documentation, recording owner decisions as ADRs, and all V1 work (defect fixes, qualification, hardware integration) that the owner directs.
- **To lift the hold, all of the following** (an agent never lifts it or edits this status on its own):
  1. **The dedicated smartphone, the first mandatory hardware dependency,** is available and has been qualified for its V1 role as the wired status display: USB data and power, lifecycle and recovery, with dated evidence in [ACCEPTANCE](ACCEPTANCE.md). Until then no V2 work is authorised.
  2. The V1 baseline is identified, the configuration backup is documented and verified, and the rollback is either exercised or its risk explicitly accepted by the owner ([RELEASE-AND-RECOVERY](RELEASE-AND-RECOVERY.md)).
  3. The owner explicitly approves commencement of V2 work, in writing, by changing this section through a reviewed change.
- **Other hardware keeps its own scope:** the physical foot pedal is a prerequisite for pedal-dependent operation (V0, capture, concert use) and the qualified four-output interface for physical multichannel playback (V6); neither is a condition for lifting the hold itself, and neither may be claimed qualified before its evidence exists ([V2-QUALIFICATION](V2-QUALIFICATION.md)).
- **The dependency model below stays as it is.** The hold is an overarching operational decision, not a technical coupling: after it is lifted, independent software milestones remain independent of the phone, pedal and interface exactly as the table says.

Naming: milestones **V0–V12** belong to the V2 programme; "V1 appliance" means the shipped M1–M9 product. V0 below is the remaining qualification of the V1 appliance.

### V1 hardware integration priorities (the active workstream during the hold)

In this order; each is a physical qualification recorded in ACCEPTANCE, none is claimed done:

1. **Dedicated wired smartphone status display** (M8): the display application and presentation of the read-only status contract ([DISPLAY](DISPLAY.md)).
2. **USB power and data communication** with the phone, including sustained charging and cable length (investigations I12). *PR 17: three-hour power run passed at 35/255 on the short cable; cable length blocked by hardware; higher brightness excluded by owner decision.*
3. **Smartphone lifecycle and recovery:** boot, reconnect, depletion and long storage (I13). *PR 17: reboot, sleep, off and host start observed; D3 open; one four-day storage observation without a battery reading; week, month and depletion pending.*
4. **Physical foot controller:** event codes, bounce, ergonomics, boot enumeration including the GRUB held-key stall.
5. **Audio interface qualification:** second-interface behaviour and any replacement interface (the four-output interface later, for V6).
6. **Remaining headless operation and rehearsal tests:** headless boot, one-hour and multi-day runs, power loss, long cables (the operator-accepted risks in ACCEPTANCE).

The hold itself does not authorise running I12/I13 as V2 investigations; what the owner directs for V1 qualification of the phone is V1 work.

## V2: creative and performance appliance (proposed, owner review pending)

**Under the V2 implementation hold above, none of this is authorised to start.** Source: [specification](specs/creative-performance-appliance.md) §14, reconciled with the milestones above and the actual technical dependencies. IDs **V0–V12** avoid colliding with M1–M9. Decisions are Proposed ([V2-DECISIONS](V2-DECISIONS.md)); no V2 milestone has started and none may weaken a V1 guarantee.

This is a **dependency model, not a waterfall**. A milestone may start as soon as its own prerequisites hold; independent milestones and investigations run in parallel. `tests/test_v2_features.py` checks that dependencies exist, are acyclic, that hardware-free milestones have no hardware gate, and the mandatory constraints below.

**Separation of concerns.** A *contract* (behaviour, testable with fixtures, simulated adapters and reference implementations) is accepted and implemented without hardware. *Technology choice* and *physical qualification* are separate columns and never gate a contract. Qualification remains mandatory before any hardware configuration is called supported, and operational readiness is the owner's separate declaration.

| ID | Milestone | Purpose | Scope / exclusions | Depends on | Contract ADRs | Gating investigations | Scenarios | Evidence | Hardware to progress | Physical qualification (separate) | Performance and compatibility |
|---|---|---|---|---|---|---|---|---|---|---|---|
| V0 | Remaining V1 qualification | Close operator-accepted M7A risks | Pedal events and boot stall, second interface, long cables, headless boot, soak, power loss; no software features | none | none | none | `cue.feature` (implemented) | `docs/ACCEPTANCE.md` rows | Pedal, OptiPlex, interfaces | Itself | Independent workstream; runs in parallel with everything |
| V1 | Domain model and operational contracts | Song, setlist, library, cue, layer and asset identity; legacy adapter (one-cue song per file); manifest schema; mode mechanism (PERFORMANCE first), command and state simulation | No playback change; no persistence of creative data | none | 0016 0017 0018 | none | appliance-modes, composite-cues | Equivalence tests over every existing cue behaviour; state-machine tests with simulated commands and the keyboard adapter | None | Pedal feel (P03) | Legacy suite unchanged; schema is a new compatibility surface |
| V2 | Transport-independent controller protocol and configuration | Typed messages, command admission, sessions, revisions, reconnection, staged YAML settings, deterministic diagnostic codes | Simulated controller only; no real transport; no network | V1 | 0023 | none | controller-and-configuration | Protocol, admission, session and race tests; config rollback tests | None | Phone transport (V11) | v1 status untouched; GO and STOP independent of the controller |
| V3 | Loudness analysis and attenuation-only normalisation | Offline LUFS/true-peak measurement and never-amplifying gain recorded per asset | Opt-in; unity stays default; pinning into published builds integrates after V4 | V1 | 0022 | I11 | audio-routing | Known-wave fixtures; ADR 0003 default test unchanged | None | Listening comparison with FOH | Import stays bounded; measurement deferred while playing |
| V4 | Asset management, storage protection, transactional publishing, and setlist export, archival and restoration | One admission policy including the USB cache, protection, immutable publication, activation, rollback, recovery; transactional export to a separate backup device, revision-aware backup evidence, explicit archival and silent restore (spec §11.4), complete before durable creative material accumulates | Existing USB cache, `cache.*` keys and the read-only root-only stick workflow unchanged; no creative content yet; persistent activation only when every ADR 0020 precondition holds; archive container chosen only after I17 | V1 | 0020 0017 0031 | I15 I17 | assets-and-storage, backup-and-archival | Fault injection and stress with simulated storage (A21-A23), A06; export, restore, archival and freshness on fixtures and simulated media (A39-A55) | None | Power loss and ENOSPC on the OptiPlex SSD; real removable-media export, removal and clean-instance restore (A42, A46) | Routine manual cleanup never required; 128 GB SSD; export never writes the import stick or blocks performance |
| V5 | Composite cue scheduling and simulated playback | Layers, offsets, loops, intro-loop-outro, release and stop policy on one sample-frame timeline; refusal of unsupported routing | Simulated engine and immutable fixtures; **no persistent show activation** (needs V4); no physical multichannel | V1 | 0019 0018 | none | composite-cues, audio-routing | Simulated-engine tests (A08-A11 simulated parts) | None | Physical rows A07, A10, A12 (V6) | USB-only mpv path unchanged |
| V6 | Physical multichannel playback integration | Backend selection and device profile on a real four-output interface | Implements the ADR 0019 contract on hardware; keeps the mpv path until parity | V5 | 0029 | none | audio-routing (hardware) | I01-I05 evidence; A07, A11, A12, A35 | Four-output interface, OptiPlex | Itself | Two behaviour contracts must stay equal |
| V7 | Audio input capture and initial offline generation | Bounded capture from one DI or an asset, offline analysis, one basic instrument, manual recipes | CREATIVE only; no AI; no live generation; fixtures stand in for capture hardware | V1 V4 | 0024 0025 0016 | I06 | creative-workflow | Fixture tests (A16, A17) | None | A15 on isolated rehearsal sends; OptiPlex isolation (I14) before heavy workloads | Workers isolated; PERFORMANCE unchanged |
| V8 | Basic instruments, effects and static stereo rendering | Piano and synth palette, basic effects, static placement, balance and width rendered into assets | No movement or stereo effects; advanced processing is V9 | V7 | 0021 | I08 | stereo-spatialization (static scenarios) | Per-channel render analysis (A33, A35) | None | Listening on the PA (A35, A38) | Asset size within creative budgets |
| V9 | Expanded recipes, movement and stereo effects | Bounded movement, delay and reverb, ping-pong, loop-seam and release continuity, mono and phase validation | Offline rendering only; nothing live | V8 | 0028 | I09 I10 I11 | stereo-spatialization (movement, validation) | A34, A37 on fixtures | None | A38 in the room | Per-channel and combined peak validation |
| V10 | Local AI interpretation of creative and spatial intent | Constrained structured output to validated recipes; manual workflow unchanged | Scripted fake model for development; model and runtime unchosen; AI never activates or publishes | V7 V8 | 0027 | none | creative-workflow, stereo-spatialization (AI) | Corpus and adversarial tests with a fake model (A18, A28) | None | I16 model benchmark on the OptiPlex | Disabling the model leaves a published show identical |
| V11 | Dedicated smartphone integration | Real transport and application against the V2 protocol | Not a prerequisite for any other milestone | V2 | 0026 | none | controller-and-configuration (hardware) | A26, A27 | Samsung S10, cables | Itself (I12, I13) | Phone failure never affects playback |
| V12 | Integrated rehearsal and concert qualification | End-to-end workflow on the full rig | Owner approval of each supported configuration | V0 V6 V9 V10 V11 | none | none | all hardware scenarios | A30-A32 | Everything | Itself | Only here may a configuration be called stage-ready |

### Mandatory dependency constraints

- The physical pedal never blocks domain modelling (V1) or command simulation; keyboard emulation exists.
- The smartphone (V11) blocks nothing; V2 is developed against a simulated controller.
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
| Samsung S10 | V1-V10 entirely; V11 can prototype against the simulated controller of V2 |
| Four-output interface | V1-V5 and V7-V10 including simulated composite scheduling; V6 and the physical rows need it |
| Rehearsal space | V1-V6, V7 and V8 on fixtures, V9 rendering, V10; only A15, A30, A38 and V12 need it |
| OptiPlex access | V1-V5 and V8-V10 in the devcontainer; V0, V6, V11, V12 and isolation, power-loss and model benchmarks need it |

### Scope to propose when the hold is lifted

When (and only when) the owner lifts the hold, the proposed first scope is **V1** (domain model and operational contracts), since ADR 0016, 0017 and 0018 are Accepted and it needs no hardware. That is a recommendation for the owner to confirm at that time, not an instruction. Software investigations (I06, I08-I11, I15) and V3 are independent and could run in parallel once authorised. Until then no V2 work proceeds.
