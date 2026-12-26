# V2 specification reconciled with the repository

Companion to [creative-performance-appliance.md](creative-performance-appliance.md) (the specification, v0.2). Baseline: main `5efe83d` (PRs #9 and #10 merged). This file records what the repository already does, what must change, what must be preserved and where the specification conflicts with accepted decisions. **It settles nothing**: every conflict needs an owner decision recorded as an ADR (proposals: the Proposed V2 ADRs numbered after 0015; register: [V2-DECISIONS](../V2-DECISIONS.md), which also explains the contract, technology, investigation, qualification and readiness layers).

Evidence level: documentation and code inspection, and the automated suite. No V2 behaviour exists. Hardware statements cite `docs/ACCEPTANCE.md` (M7A, partial).

## 0. Owner decisions that supersede wording in the specification

| Date | Decision | Effect on this specification |
|---|---|---|
| 2026-12-25 | **V2 development authorised** by the owner (PR 20): the implementation hold is lifted, the remaining ZenPad qualification gaps and the unexercised-rollback risk are accepted, and the baseline tag `v1-baseline-2026-12-25` is authorised. Accepts no Proposed ADR and qualifies no hardware | Nothing in this specification changes status. Implementation is still governed by Accepted ADRs and planned scenarios; the first milestone is V1 (ROADMAP) |
| 2026-12-25 | The ASUS ZenPad P01Z (Android 5.0.2, API 21, x86) is the intended management device for Cue going forward, including V2; no separate smartphone is acquired | Wherever the specification, ADR 0026, the V2 scenarios or the V2 hardware tables say "smartphone", "phone" or "Samsung S10", read "management device (ZenPad)". The wording is not rewritten here. API 21 and x86 are requirements of the initial V2 management application; the existing native application and AOA link are the starting point. The hold is unchanged. [ROADMAP](../ROADMAP.md) |
| 2026-12-25 | **Owner-directed refinements (this change): sampled instruments and a free factory library, non-destructive layer editing with selective regeneration, and musical context awareness.** They are functional requirements with proposed architecture; no Proposed ADR is accepted, no technology (SFZ, sfizz or any other) is selected, and nothing is implemented, provisioned or qualified | Spec §8.5 to §8.7 and §10.4, ADR 0033 (new, Proposed) and refinements to ADR 0020, 0023, 0024, 0027 and 0031 (all Proposed; no Accepted ADR edited). The shared 8 GiB "models and instruments" allowance of spec §11.1 and ADR 0020 is superseded by separate instrument (target 5 to 8 GiB, ceiling 10 GiB) and model budgets (conflict C16). Placement in V0–V12: ROADMAP and spec §14 |

| 2026-12-25 | **Second owner-directed refinement: advanced synthesis and the atmospheric sound palette** (spec §8.8). Synthesis is first-class beside sampled instruments; Surge XT is the primary candidate engine, Yoshimi and Cardinal alternatives; no engine is selected; a managed synthesis-asset category of about 1 GiB is added | Spec §8.8, ADR 0033 extended (Proposed), ADR 0020, 0024, 0027 refined, I23 to I25, conflicts C18 and C19 below. Nothing is installed, selected or implemented |

| 2026-12-25 | **Consolidation and review remediation (F01 to F05)** of the instrument, layer, context and synthesis refinements: staged candidate, qualification, selection and provisioning lifecycle (spec §8.9); explicit-over-inferred musical-context precedence and context-change rules (§8.7.3, §8.7.8); one operation admission matrix (§10.4); acceptance-row ownership by milestone (ROADMAP); profile and dependency versioning (§8.8.9); obsolete Samsung S10 wording corrected | No Proposed ADR accepted; nothing implemented, installed or qualified |

| 2026-12-25 | **Third owner-directed refinement: creative sessions and multi-cue authoring (spec §8.10) and persistent review and independent audition (§8.11).** Sessions, cue slots, captures and takes extend the existing domain model; deferred rendering and bounded jobs; contextual GO and STOP; review of retained material independent of the band, input, stick, AI and engines | ADR 0024, 0020, 0023, 0025, 0027, 0031 refined (all Proposed), I26 and I27, A86 to A99, conflict C20. No Accepted ADR edited or accepted; nothing implemented |
| 2026-12-25 | **Final owner decisions OD-01 to OD-04 and remediation F06 and F07** (final change of PR 23): provisional song drafts in CREATIVE (C20 resolved, ADR 0034); authored creative preview integrated at checkpoint IC1 from independent V5 and V7 work (the open question on V5 and V7 dependencies resolved); STOP acts on the foreground operation only with explicit job cancellation (F06); explicit stereo audition with a strict performance boundary (F07) | spec §8.10.8, §8.10.13, §8.11.8, §8.11.9, §10.4, A100 to A103, ROADMAP IC1; no other ADR status changed; nothing implemented |

## 1. Existing behaviour that already satisfies V2 requirements

| V2 requirement | Existing contract | Evidence |
|---|---|---|
| Offline, headless, silent boot (§1.2.1, A03) | ADR 0014, REQUIREMENTS M4; no runtime network imports | `features/cue.feature` (Offline operation, M4 scenarios); M7A three offline cold boots (monitor connected; headless boot NOT RUN) |
| Root-only USB setlist, numeric-prefix ordering, validation, transactional cache, idle-only activation (§5.1, A01/A02) | ADR 0002, 0004–0008 | Feature files; M7A FAT32 and exFAT import PASS |
| One GO plays one cue; no automatic playback; no wrap; navigation ignored while playing (§6.1, A04/A05) | `cue/state.py`, REQUIREMENTS M1/M3 | `cue.feature`; M7A keyboard rows |
| HID commands share one boundary with the terminal (§10.3 arbitration) | ADR 0012 | `tests/test_hid*.py` |
| Interface never silently substituted (§7.1, A11 partly). Four distinct discovery outcomes: **ambiguous** before GO refuses GO; **indeterminate** reads (unreadable ALSA/sysfs) refuse GO but never abort a running session or select another interface; **another device appearing** during playback does not interrupt the session; **confirmed removal** of the bound device ends the session as an error (cue retained, nothing resumes) | ADR 0013 incl. M7A amendment (PR #9) | `tests/test_audio.py` (`Lifecycle`); `features/cue.feature` M7A audio scenarios; M7A iD4 rows (physical second-interface behaviour NOT RUN) |
| Read-only status, 4 Hz, 2 s staleness, privacy-by-construction (§10.3, §3) | ADR 0015, `docs/DISPLAY.md` | `tests/test_status_view.py`, fixtures |
| Failure isolation of optional consumers (§3) | ADR 0015 §3 | `tests/test_publisher.py` |
| Read-only diagnose (§12) | REQUIREMENTS M4.5 | `tests/test_diagnose.py` |
| YAML configuration with strict validation (§12) | `cue/config.py`, ARCHITECTURE | `tests/test_config.py` |
| Storage bounded, never evicting active/previous (§11 for USB cache) | ADR 0007 (20 GiB / 8 GiB / 15 GiB reserve / one previous) | `tests/test_cache.py` |
| Original source never modified (§1.2, §5.1) | ADR 0004 | `cue.feature` "Discovery never modifies the source" |

## 2. Existing behaviour requiring extension

| Area | Extension needed | Milestone |
|---|---|---|
| Cue model | Today a cue is one file; V2 needs cue, layers, assets and stable identities with the legacy one-layer adapter | V1 |
| State machine | Add layer scheduling, "required indefinite layer", authored stop policy; existing states `EMPTY STARTING PLAYING STOPPING COMPLETE ERROR READY` remain | V1, V5 |
| Playback | One mpv process per session cannot synchronise two buses; a shared-clock backend is required only for composite cues | V4, V5 |
| Audio selection | ADR 0013 selects the sole USB interface; V2 needs device profiles with verified channel maps | V4 |
| Configuration | Staged, revisioned apply and rollback; today a static file read at start | V2 |
| Storage | One admission policy across cache, creative, published, models, logs; today only the USB cache is budgeted | V6 |
| Control protocol | v1 status is read-only; a separately versioned command protocol is new | V2 |
| Diagnostics | Add creative and routing codes; keep the privacy rules of ADR 0015 | V2+ |
| Feature traceability | `@test:` tags exist for implemented scenarios; V2 adds status and requirement tags (see [README](README.md)) | this PR |

## 3. Contracts that must be preserved

These are not changed by this PR and may change later only through an accepted ADR with migration and tests:

1. Boot, recovery, reconnection, import, navigation and completion never start audio.
2. Raw USB cues: STOP re-arms the **same** cue; natural completion arms the next without playing; no wrap; COMPLETE: PREVIOUS arms the final cue, RESET arms cue 1.
3. NEXT/PREVIOUS/RESET and a second GO are ignored while STARTING/PLAYING/STOPPING; playback errors never advance.
4. Explicit/auto USB selection with no fallback output; ambiguity or indeterminate discovery refuses GO but never aborts a session.
5. Import: read-only source, validate and stage before activation, last valid cache retained, no import interrupts playback, automatic idle activation (ADR 0008).
6. The v1 status schema (`cue.status` v1) and its consumers; new protocol versioned separately.
7. Fixed unity level for existing installations (ADR 0003) until an accepted ADR enables attenuation-only normalization as an opt-in policy.
8. Unprivileged service, narrow polkit and udev scopes, no network dependency (ADR 0005, 0011, 0014).
9. Stderr/journal logging, no application log files (REQUIREMENTS M2).

## 4. Conflicts between V2 and accepted decisions

| ID | Specification | Existing decision | Why it matters | Proposal |
|---|---|---|---|---|
| C01 | §7.3 attenuation-only loudness normalisation, measurement and pinned gain | ADR 0003: fixed unity gain; "loudness normalisation: audio processing, out of scope"; mpv flags `--replaygain=no`, no filters | The V2 normalisation is a deliberate exception to an accepted ADR | **Resolved 2026-12-26:** ADR 0022 (Accepted) amends ADR 0003 for the opt-in policy only; ADR 0003's text and history stay, the default stays unity and its test is unchanged |
| C02 | §7.1 deterministic synchronised playback of two independent stereo buses with verified routing | ADR 0001: one mpv process per playback session over JSON IPC | The current path satisfies the requirement only for one stereo stream. Which technology meets it for composite cues is an investigation outcome and is neither selected nor excluded here | ADR 0019 (technology-neutral contract, simulated scheduling) and ADR 0029 (backend, after I01–I05 on hardware); ADR 0001 stays valid for USB-only until superseded |
| C03 | §7.1/SP-23 no silent channel reduction, explicit verified channel map | ADR 0013 targets `plughw:CARD=...`, "so ALSA converts rate, format and channels" | `plughw` can silently down- or up-mix; a four-channel cue must not rely on it. Also REQUIREMENTS "Deferred: multichannel routing" | ADR 0019 (device profile and verified bus map; no channel conversion relied on) and ADR 0029. Today's USB-only stereo behaviour unchanged |
| C04 | §6.1 second STOP during STOPPING hard-aborts | REQUIREMENTS M1 #5: STOP while STOPPING is ignored | Changes an accepted STOP contract | ADR 0018 **Accepted** (option A, 2026-12-20); prepared cues only, USB-only unchanged |
| C05 | §6.2/P01 STOP on an operator-ended prepared cue completes it and arms next | REQUIREMENTS: STOP re-arms same cue; ARCHITECTURE safety invariants | Different advancement semantics for prepared cues. Alternative: re-arm after every STOP | ADR 0018 **Accepted** (option A, 2026-12-20). Existing USB-only semantics are fixed |
| C06 | §5.2/P04 prepared show persists across USB insertion | ADR 0008: inserted setlist activates automatically when idle | Needs a profile switch; USB-only stays default | ADR 0017 **Accepted** 2026-12-20 (appliance authoritative, import source, two profiles, explicit apply, activation-time build) |
| C07 | §11.1 shared storage budgets (creative 8, durable 12, models and instruments 8 GiB; the last was refined on 2026-12-25, see C16) | ADR 0007: only the USB cache is budgeted; `cache.*` keys | New categories, shared accounting, no double count; sum of ceilings (48 GiB + 15 GiB reserve) must be checked on the real SSD | ADR 0020 (**Accepted 2026-12-26**: the USB cache is one category of the shared policy, existing keys keep their meaning, no speculative ceiling is approved; **implemented as accounting and admission in V4.1**, `cue/storage/`) |
| C08 | §10.3 bidirectional command protocol | ADR 0015 / REQUIREMENTS M5.1: read-only projection that "accepts nothing back"; no socket or USB networking | New authority boundary; must be additive and separately versioned | ADR 0023 (transport-independent contract, no network transport) and ADR 0026 (phone transport and lifecycle, hardware) |
| C09 | §3/§8 creative generation, synthesis and effects inside the appliance | AGENTS.md "Keep audio processing external"; ARCHITECTURE "No database"; deferred speculative scope | Direct scope change; AGENTS.md is amended in this PR to say V2 scope is governed by the specification and proposals, not enabled | ADR 0021, 0024, 0027, 0028 |
| C10 | §4 modes (PERFORMANCE/CREATIVE/MANAGEMENT) | No mode concept; import and activation happen in the one mode | Existing behaviour is "PERFORMANCE plus bounded import"; mode transitions need an authoritative state owner | ADR 0016 (state and modes) and ADR 0025 (isolation requirements) |
| C11 | §6.1 state table lists NOT_READY, READY, PLAYING, STOPPING, COMPLETE, ERROR | Code has EMPTY and STARTING also; ERROR recovery (STOP acknowledges; NEXT/PREVIOUS/RESET re-arm) | Map onto existing states, do not create a parallel machine | ADR 0016/0018 |
| C12 | §5.1 "numeric prefixes" generally | ADR 0002: `<digits>_<name>`; no underscore means unnumbered | Preserve exact rule; spec text is descriptive only | none (spec wording defers to ADR 0002) |
| C13 | §14 Wave numbering | `docs/ROADMAP.md` uses M1–M9 including M7A; no M6 | Avoid two numbering systems | Roadmap uses V0–V12 (see [ROADMAP](../ROADMAP.md)) |
| C14 | §6.3 Left/Center/Right pedal mapping | Mappings are configuration; pedal event codes unqualified; GRUB held-key finding | Mapping stays provisional | none |
| C15 | §11.4 and §1.2.15: export, archival and restoration as a first-class capability, with backup evidence bound to immutable revisions | Earlier §11.4 text described a generic export; ADR 0017 says created audio is never written to the stick; ADR 0020 has no export, archival or backup-evidence contract | Generic wording is replaced by one definition; the stick stays read-only and a separate writable backup device is added; retention classes refine ADR 0020 without amending it | ADR 0031 (**Accepted 2026-12-26**; extends ADR 0017 and 0020, amends none; archive container still open: ADR 0037 Proposed) |
| C16 | §11.1 one shared "Models and instruments" budget of 8 GiB (spec v0.3, ADR 0020 text) | Owner direction 2026-12-25: instrument library target 5 to 8 GiB with an initial ceiling of 10 GiB, AI models budgeted separately | The summed ceilings change (58 GiB plus the 15 GiB reserve, against about 119 GiB on the 128 GB SSD); instruments must never be evicted by cleanup | Spec §11.1 reconciliation, ADR 0020 and ADR 0033 (Proposed); real capacity to be verified before approval (I15) |
| C17 | §8.3 "one sampled keyboard or bell" as an example palette; AGENTS.md "keep audio processing external" | Owner direction: sampled acoustic instruments are first-class; rendering them is audio processing inside the appliance | Same lifting as C09, per capability and only on acceptance | ADR 0033 (Proposed), ADR 0024 |
| C18 | §11.1 summed ceilings of 58 GiB plus the 15 GiB reserve (first refinement) | A synthesis-asset category of about 1 GiB is added, giving three separate categories (sampled instruments, synthesis assets, AI models) in place of the former shared allowance | Sum becomes 59 GiB plus the reserve = 74 GiB against about 119 GiB; verify on the real SSD | Spec §11.1, ADR 0020 and ADR 0033 (Proposed) |
| C19 | A GPL-family synthesiser engine (Surge XT is understood to be GPL-3) versus AGENTS.md: no new runtime dependency without an ADR, and the repository licence | Whether Cue may link, ship or only invoke the engine as a separate worker is a licence and architecture question | Licence assessment is part of I23; the engine runs as an isolated creative worker only (ADR 0025), never in the playback path | ADR 0033 and a later technology ADR |
| C20 | §8.10.2, §8.10.13 a provisional song draft created in CREATIVE | ADR 0017 (Accepted): grouping imported files into songs is done in MANAGEMENT; a stick imports as one-cue songs | A session needs a song to attach captures to before the operator knows the structure | **Resolved by owner decision OD-01 (2026-12-25), ADR 0034 (Accepted).** Drafts are created and developed in CREATIVE, are authoring state outside the published library, setlists and builds, and are published only in MANAGEMENT; ADR 0017 is clarified, not rewritten |
| C21 | §11.1 "LRU eligible cleanup", the 14-day expiry of abandoned takes and drafts, and §11.2 "evict eligible older drafts"; ADR 0020's allowance to reclaim "old drafts" and unreferenced imported songs automatically | Owner decision 2026-12-26 (V4): automatic cleanup must never silently dispose of meaningful rehearsal work; retained songs, takes and drafts are operator material and are never removed for disuse | Age and recency heuristics are removed for operator material; only explicitly disposable candidates and abandoned working material are cleaned automatically | **Resolved by owner decision 2026-12-26**, recorded in ADR 0020 (refinement), spec §11.1, §11.2 and §11.5.1 |
| C22 | Spec §11.4.7 and ADR 0020 describe category usage only on the future management screen; V1 display (ADR 0030) and `cue.status` v1 carry no storage state | Owner decision 2026-12-26: a compact storage indicator on the main display, with thresholds, in every mode | A new read-only indicator must not change the deployed `cue.status` v1 or the deployed ZenPad application | **Resolved**: the indicator is a logical contract delivered by `inspect.storage` (ADR 0023, additive) and consumed by the V11 display under the existing freshness rule; spec §11.5.2; nothing deployed changes |
| C23 | ADR 0031's "the display offers Save setlist to USB from the warning" and archival after export | Owner decision 2026-12-26: after a verified backup only an optional, dismissable shortcut to the separate review; no combined backup-and-delete | Prevents backup from becoming a deletion path | **Resolved**: ADR 0031 refinement, spec §11.5.4 |
| C24 | ADR 0020's allowance for unreferenced imported songs and spec §11.1 describe USB-sourced material uniformly | Owner decision 2026-12-26 (PR 27 review): transient USB cache content is appliance-managed; imported songs explicitly retained in the library are operator-managed; an ordinary import does not retain | Reading every import as retention would make the cache permanent; reading every import as cache would let the appliance discard retained songs | **Resolved by owner decision 2026-12-26**: ADR 0020, spec §11.5.1, STORAGE.md |
| C25 | Spec §11.5.2 said the reserve and percentages "remain authoritative" without separating health from admission | Owner decision 2026-12-26: 85 % and 95 % are health signals; admission is the reserve, ceilings, pending reservations and the operation's needs | CRITICAL alone does not prohibit a safely admitted operation; the reserve still restricts immediately | **Resolved by owner decision 2026-12-26**: ADR 0020, spec §11.5.2, `cue/storage/policy.py` |
| C26 | ADR 0036 (first version) described retention by the active and previous pointers and "visible only when named by the pointer" | ADR 0020, ADR 0017 and spec §11.1 retain songs, setlists, takes and editable material independent of what is selected for performance | The pointer model would let garbage collection reclaim retained material | **Resolved 2026-12-26**: ADR 0036 corrected (five concerns, derived references over all retention roots, conservative collection, five meanings of rollback) and Accepted by the owner after independent review (architecture only; schema and implementation are V4.2) |

## 5. Decisions requiring owner approval

**Added 2026-12-25 (Proposed, awaiting the owner):** P15 sampled instrument library and catalogue (ADR 0033), P16 non-destructive layer editing (ADR 0024), P17 musical context (ADR 0024, 0027). **Decided 2026-12-20 (ADR 0016, 0017, 0018 Accepted):** P01 option A (C04, C05), P02 GO ignored while PLAYING, P04 USB-only and prepared-show profiles (C06), modes and import (C10, C11). **Still open:** P05 bus and device-profile contract (backend selection is separate) · P07 loudness policy (C01) · P08 storage and protection · P14 export, archival and restoration (C15) · P13 spatial defaults. Qualification concerns rather than contract decisions: P03 pedal count and navigation, P10 phone lifecycle. Also: whether AGENTS.md "keep audio processing external" is lifted per capability for V2 (C09). Full register: [V2-DECISIONS](../V2-DECISIONS.md).

## 6. Hardware-dependent assumptions

| Assumption | Needs | Status |
|---|---|---|
| Four independent physical outputs on a replaceable USB interface under Linux | Qualified four-output interface (UMC1820 retest or other) | Unqualified; iD4 is stereo only |
| Bus-to-jack mapping, shared clock, loopback latency | Interface plus measurement rig | NOT RUN |
| Real foot pedal event codes, bounce, boot enumeration (GRUB held-key stall) | Physical pedal | NOT RUN (spare keyboard only) |
| Management-device power and data at 2–10 m, AOA or serial, kiosk lifecycle, storage | ZenPad P01Z (the Galaxy S10 of earlier drafts is superseded), cables, time | PARTIAL on the short cable (ACCEPTANCE M8, PR 17); the rest NOT RUN |
| Isolated DI sends from the rehearsal rig, feedback safety | Rehearsal space access | NOT RUN |
| CPU headroom for synthesis, effects and a local model on the OptiPlex 9020 | OptiPlex measurements | NOT RUN |
| Stereo image, mono compatibility and positions in a room | Band and rehearsal PA | NOT RUN |

## 7. Technical investigations before choosing solutions

See [INVESTIGATIONS](../INVESTIGATIONS.md) (I01–I27, each classed `software` or `hardware`; only software ones gate a contract). Audio engine, synthesis engine, sampler and instrument format (SFZ and sfizz are only candidates to investigate: I18, I19, I20), plugin hosting, panning law, ML runtime, phone OS, USB accessory transport and storage technology are deliberately unchosen.

## 8. Defects noticed while reconciling

No new defects were found in this inspection. Known residues remain as recorded in `docs/ACCEPTANCE.md` ("Remaining before V1 can be called stage-ready": `ImportStatus` `removed` never emitted, `test_headless` ResourceWarnings, last import outcome forgotten on restart by design).
