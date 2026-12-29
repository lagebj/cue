# Cue — Creative and Performance Appliance
## Functional and architectural specification

| Field | Value |
|---|---|
| Version | 0.5 — repository draft, consolidated and review-remediated (owner review pending); adds setlist export, archival and restoration (§11.4) and, as owner-directed refinements of 2026-12-25, sampled instruments and the factory library (§8.5), non-destructive layer editing (§8.6) and musical context (§8.7), then advanced synthesis and the atmospheric sound palette (§8.8), then creative sessions and persistent review (§8.10, §8.11); v0.6 (2026-12-27, specification refinement, owner direction) adds adaptive musical timing, rehearsal learning, the REHEARSAL mode and per-layer gain as contracts (§4.2, §7.5, §7.6, §8.12, §11.6; ADR 0038 to 0041 Accepted by the owner on 2026-12-27; nothing implemented) |
| Date | 20 December 2026 |
| Project | [lagebj/cue](https://github.com/lagebj/cue) |
| Target | Dell OptiPlex 9020 USFF, Debian 13, 16 GB RAM, 128 GB SSD |
| Audience | Band/operator, technical owner, coding agent |
| Baseline | M1–M5 and M7A (partial), through merged PR #10 (main `5efe83d`; PR #9 merged as `a37908f`) |
| Status | Proposed target contract; not a claim of implementation or hardware qualification. No V2 behaviour is implemented. |
| Implementation | **Development authorised** by the owner on 2026-12-25 (the earlier hold is lifted; see [ROADMAP](../ROADMAP.md)); nothing is implemented yet. Authorisation does not accept any Proposed ADR, qualify hardware or declare readiness. |
| Governance | See [docs/specs/README.md](README.md) for how this document relates to requirements, features, ADRs, tests and acceptance evidence. Reconciliation with the repository: [reconciliation.md](reconciliation.md). |

---

## 1. Purpose and design intent

Cue is a portable, offline, dedicated audio appliance for a band. Its original purpose is to play an ordered set of prepared audio clips from USB, on demand, using a foot controller. The expanded purpose is to let musicians create complementary musical layers during rehearsal, combine those layers with existing samples, and perform the resulting arrangements reliably without a dedicated additional musician.

Cue is not a DAW, a general-purpose computer, an autonomous band member, a compulsory backing-track system, or a live AI music generator. It should add texture, space, movement, harmonic support and occasional restrained melodic detail. The band remains the focus. Silence is a valid and desirable contribution.

**The band leads. Cue follows the operator. Complexity belongs in preparation and the appliance, not in the pedal interaction during performance.**

### 1.1 Requirements language

- **MUST / MUST NOT**: acceptance requirement for the proposed architecture, unless explicitly assigned to a later milestone.
- **SHOULD**: default preference; deviations need a documented reason.
- **MAY**: optional extension.
- **Proposed default**: a value or design decision offered for owner review, not an already ratified decision.
- **Qualification gate**: a claim that requires testing on the actual hardware before being promoted to a supported capability.

This document is a product and architectural contract, not a commitment to one language, audio framework or machine-learning runtime. The coding agent must reconcile it with the current repository and ADRs before changing implementation. Existing behavior is preserved unless a change is explicitly approved and migration is covered.

### 1.2 Non-negotiable outcomes

1. Power on and reach a silent, usable state without internet, LAN, Wi-Fi, Bluetooth, monitor, keyboard or login.
2. Existing root-only USB setlist playback remains a first-class workflow; it does not require creative features, a smartphone or AI.
3. Rehearsal and concerts use the **same performance engine, cue manifests and operator commands**. (The REHEARSAL mode of §4.2 (ADR 0039, Accepted) keeps this: it is a different mode of the same engine, not a different engine.)
4. All concert material is prepared, auditioned, approved and published before performance. In Performance Mode there is no audio generation, input-driven synthesis, AI interpretation, transcription or creative rendering. *Refinement accepted by ADR 0038 (Accepted, owner, 2026-12-27; the sentence above stands as the rule and is amended only by this one limited exception, which AGENTS.md also records):* a deliberate, limited exception admits bounded rhythmic reference observation and adaptation of explicitly approved timing-sensitive layers (§7.5.2); generation, synthesis, AI, transcription, persistent learning and creative rendering stay prohibited.
5. A single GO operates one logical cue, irrespective of the number of files, layers, loops or buses behind it.
6. STOP must end every active layer of that cue; it must not be dependent on the display or AI.
7. No automatic playback at boot, import, mode change, reconnection, recovery, navigation or natural completion.
8. Imported audio and creative audio can play simultaneously, with independent stereo outputs.
9. The appliance controls storage automatically, with hard limits, protected published content and recoverable transactions.
10. The smartphone is a dedicated wired human interface, not the authority over audio or persistent state.
11. Hardware is replaceable. Audio interface and controller capability are verified per device; no silent fallback to an unintended output.
12. Experimental capabilities must not compromise the original playback appliance.
13. Stereo is a creative dimension prepared in rehearsal (§7.4): all spatial behaviour is rendered into approved stereo assets before publication, and performance reproduces it without AI, random modulation, live analysis, generation or a phone (live analysis here means anything beyond the bounded rhythmic reference observation that §7.5.2 proposes and ADR 0038 would, if accepted, admit). Imported finished material on Bus A keeps its original stereo image.
14. Original imported audio files are never modified; storage is automatic, bounded and recoverable; YAML remains the appliance configuration format.
15. Cue is never the only place where the band's creative and performance material exists. From MANAGEMENT, using only the dedicated display, the operator can save a published setlist or selected songs to a separate writable USB device, verify the result, reclaim local space deliberately and restore the material later, without a network, keyboard, console or manual filesystem work (§11.4). Export, restore and archival never play audio, never run during PERFORMANCE and never weaken the protection of published builds.
16. *(Owner direction, 2026-12-27; ADR 0038 to 0041 Accepted as contracts; mechanisms undecided and limits set by measurement.)* **Cue follows the band without becoming something the band has to follow.** The band plays organically, without a click track; Cue estimates pulse and tempo from a suitable rhythmic reference and adapts only approved, timing-sensitive layers, within qualified bounds, and degrades to approved behaviour when evidence is lost. Free-running material remains fully usable without any reference. Reliability of playback and STOP outranks the quality of adaptation (§7.5).

## 2. Current baseline and outstanding qualification

Repository evidence inspected: PR #2 (USB cache), #3 (HID/navigation), #4 (headless/audio), #5 (diagnostics), #8 (status), #9 (merged as `a37908f`: indeterminate ALSA reads and managed udev cleanup) and #10 (merged as `5efe83d`: consolidated M7A acceptance record). Current main: `5efe83d`. Version 0.2 reconciles the draft against the repository documents, ADRs 0001–0015 and `features/cue.feature` (see [reconciliation.md](reconciliation.md)); it is not a line-by-line audit of every source file.

| Area | Existing contract or reported state | Required treatment |
|---|---|---|
| Import | Root audio files, read-only USB, validation, transactional cache, idle-only activation, cleanup | Retain original workflow and ordering, including arbitrary numeric-prefix width |
| Playback | mpv/ALSA, one logical cue, explicit GO/STOP, no wrap/automatic play | Add composite playback behind the same contract; preserve compatibility |
| Navigation | PREVIOUS/NEXT/RESET idle navigation; PREVIOUS from COMPLETE arms final cue | No loss of rehearsal navigation |
| HID | evdev, identity, edge commands, optional navigation long press; no commands on reconnect | Preserve reliability; do not depend on a specific pedal model |
| Hardware | Sole USB audio device automatic selection; no unintended fallback | Add explicit multichannel capability profiles when required |
| Operations | Headless systemd appliance; read-only diagnose | Retain offline use, operator-run deployment/rollback |
| Status | v1 JSON snapshot /run/cue/status.json, 4 Hz, stale after approximately 2 s | Keep old consumer compatible; version new control protocol separately |
| Qualification | M7A (partial, 2026-12-19, revision `a37908f`): iD4 and spare-keyboard playback, HID, USB import/cache, M5 status and three offline cold boots exercised on the OptiPlex; many rows are operator-accepted risk or NOT RUN; the real pedal, display and any multichannel interface are unqualified | Evidence and gaps live in `docs/ACCEPTANCE.md`. No stage-ready claim. |
| PR #9 | Merged. Indeterminate ALSA reads never abort or redirect playback; managed controller udev rule converges (ADR 0013 amendment) | Preserve. Physical fault not reproduced; covered by simulated tests only |

The current USB cache policy (`cue/config.py`, ADR 0007) is 20 GiB total, 8 GiB per setlist and a 15 GiB minimum free-space reserve, with at most one previous generation. This specification does not change them. The M7A record observed about 102 GB free on the target SSD.

Target hardware is the OptiPlex, not a newer development machine. The intended management device is the ASUS ZenPad P01Z (owner decision 2026-12-25); the Samsung Galaxy S10 and HTC One M8 named in earlier drafts are superseded. The physical display is only partly qualified (ACCEPTANCE) and the final foot pedal is not. The Behringer UMC1820 failure at rehearsal is not evidence that the interface is incompatible; a boot failure was observed subsequently. Retest the complete output path.

## 3. System boundaries and responsibilities

```mermaid
flowchart TD
    subgraph Controller["Operator area (2–10 m from appliance)"]
      Phone["Dedicated smartphone / touchscreen"]
      Pedal["USB HID foot controller"]
    end
    subgraph Cue["Headless OptiPlex appliance"]
      Link["USB controller transport"]
      Core["Authoritative mode, cue and command state"]
      Perf["Performance engine"]
      Creative["Creative workers: capture, analysis, synthesis, render"]
      AI["Optional local intent interpreter"]
      Assets["Validated assets, recipes, manifests and settings"]
      Storage["Shared storage and retention guard"]
      Status["Read-only status publisher"]
      Phone <-->|USB data + power| Link
      Pedal -->|USB HID| Core
      Link <-->|Validated commands/status| Core
      Core --> Perf
      Core --> Creative
      Creative --> AI
      Creative <--> Assets
      Perf -->|Read approved assets| Assets
      Assets --> Storage
      Core --> Status
      Status --> Link
    end
    USB["USB setlist stick (read-only)"] --> Assets
    Backup["Backup USB (separate, writable, explicitly selected)"] <-->|MANAGEMENT only, operator-confirmed| Assets
    Rig["Selected isolated analog rehearsal sends"] --> Interface["USB audio interface"]
    Interface -->|Selected inputs in Creative Mode only| Creative
    Creative -->|Audition, controlled output| Interface
    Perf -->|Synchronized buses| Interface
    Interface --> A["Bus A: sample L/R → FOH or recording"]
    Interface --> B["Bus B: atmosphere L/R → external FX → FOH or recording"]
```

Principles:

- Core owns mode, command arbitration, readiness, playback instance, active/pending set, storage references and authorization. There is one authority, not competing state machines in the phone, AI and player.
- Performance engine is logically isolated from creative workers. Prefer process isolation and enforce resource limits if practical. An optional feature can fail independently.
- Audio engine owns the physical playback stream. Creative audition and performance cannot independently contend for the same device.
- Asset/manifest store is local, durable and authoritative; smartphone stores at most UI preferences and bounded temporary state.
- Export, restore and archival are appliance-owned storage transactions (§11.4). The display sends semantic commands (for example "save setlist to the selected backup device"); it never mounts media, writes files or deletes paths.
- Status publication remains non-blocking, bounded and independent of consumers.
- USB data/control must not create a network dependency; temporary maintenance Wi-Fi may be used only during explicit service work.
- Physical FX units are outside the software safety envelope. Cue controls its own signal and stopping, not tails, volume changes or feedback created downstream.

## 4. Modes and lifecycle

| Mode/state | Intended use | Allowed | Prohibited |
|---|---|---|---|
| PERFORMANCE | Concert and practice playback of published, selected performance material (the V1 behaviour). *Refinement accepted by ADR 0039: rehearsal playback with the band that collects timing evidence moves to REHEARSAL* | GO, STOP, navigation, status, safe shutdown; read-only inspection; *accepted, not implemented (ADR 0038): bounded rhythmic reference observation and adaptation of approved timing-sensitive layers using the approved timing profile* | Capture, generate, audition draft, change settings, publish/delete, AI; *also not admitted: persistent learning, profile approval or change, any arrangement or gain change* |
| REHEARSAL *(accepted, not implemented, ADR 0039)* | Playing approved or explicitly selected rehearsal material with the band through the same playback and timing engine as PERFORMANCE; observing timing; collecting bounded timing evidence; trialling candidate timing profiles; repeating songs and passages. **Not a creative-generation mode** | GO, STOP, navigation, status; rhythmic reference observation and adaptation; accumulating bounded volatile evidence and, while idle, committing it; selecting a candidate profile for a trial; read-only inspection | Capture, generation, AI, layer or gain editing, publish or activate, settings, storage management, export, restore, any change of an approved profile except the explicit idle approval of §8.12.4 |
| CREATIVE | Rehearsal preparation | Capture, creative sessions (planned or exploratory), analysis, intent, render/live experimentation where qualified, audition and persistent review of retained material, edit and approve drafts | Automatic performance playback, uncontrolled live source monitoring, modifying published versions |
| MANAGEMENT | Idle maintenance | Settings, diagnostics, storage, import, **export, restore and archival (§11.4)**, profile/select/publish management | Sound generation or performance GO unless explicit return to PERFORMANCE |
| BOOT / SHUTDOWN / RECOVERY | System lifecycle | Recover and validate transactions; initialize silently; stop/release resources | Trigger playback, restore a running session, resume recording |

### 4.1 Mode rules

- Every cold boot defaults to PERFORMANCE, restores the last valid selected set/profile if available, and is silent. It may instead be NOT READY; never silently substitute a materially different set.
- Mode change requires an explicit operator action while idle. It must not reinterpret a held pedal, resume playback, initiate audition or start input capture.
- Before entering PERFORMANCE, cancel/join creative jobs, close capture handles, finish/abort writes safely and verify resources. If transition cannot quiesce, report failure rather than arm uncertain playback.
- Before entering CREATIVE or MANAGEMENT, all active performance audio must have ended, including configured in-appliance releases. Stop first; mode changes are not STOP.
- A mode transition increments a control epoch, clears pending mode-specific commands and requires fresh physical edges after release.
- Disconnecting the phone does not pause or stop a performance, change mode, or trigger anything. Creative capture has duration and storage bounds and can still be stopped by pedal; do not leave indefinite unattended generation. On disconnection, prohibit new phone-dependent operations until a valid session returns; provide a documented local cancel/recovery path. Reboot returns to silent PERFORMANCE.
- A keyboard can emulate HID commands for qualification, but the final appliance must not depend on a keyboard.
- Export, restore, archival and every destructive storage operation are admitted only in MANAGEMENT while the appliance is idle (no cue STARTING, PLAYING or STOPPING, no pending transaction that conflicts). They are refused, with a stable reason code, in PERFORMANCE and while a cue is active; they never start audio, never arm or advance a cue and are never a side effect of a mode change. An export or restore in progress blocks the transition to PERFORMANCE until it is finished or safely cancelled; if it cannot be quiesced, entering PERFORMANCE fails rather than arming uncertain playback. Cancellation and USB removal leave the previous state intact (§11.4.4).
- *Accepted, not implemented (ADR 0039):* REHEARSAL follows the same lifecycle: a cold boot never enters it (PERFORMANCE is the boot mode), entering and leaving it is explicit and idle-only, it increments the control epoch and requires fresh button edges, it never starts playback, recording, generation or estimation-driven audio, and it needs no pedal combination. Entering REHEARSAL or PERFORMANCE requires creative jobs cancelled and joined; entering CREATIVE or MANAGEMENT requires all audio ended. Display disconnection never starts playback and never changes mode. Existing V1 operation is PERFORMANCE and is unchanged.
- Management or creative activities cannot consume resources while PERFORMANCE is active, except existing bounded USB/cache operations and bounded health/status functions. New import behavior must obey the established noninterference contract. Bounded import validation/loudness metadata calculation while silent is not creative generation; defer added heavyweight analysis when playback is active.

### 4.2 Mode summary by operation class (ADR 0039, Accepted)

A summary, not a second matrix: **the operation admission matrix of §10.4 is the single authority**, and where this table and §10.4 differ, §10.4 governs. Y = admitted (idle or active as §10.4 states), no entry = refused with a stable reason.

| Operation class | PERFORMANCE | REHEARSAL | CREATIVE | MANAGEMENT |
|---|---|---|---|---|
| GO, STOP and navigation of approved cues | Y | Y | | |
| Read-only inspection; import (bounded, silent) | Y | Y | Y | Y |
| Rhythmic reference observation and bounded adaptation of approved timing-sensitive layers (volatile) | Y | Y | | |
| Input signal-presence and level check (read-only, no audio output) | | Y | Y | Y |
| Accumulating timing evidence; committing it while idle; producing a candidate profile | | Y | | |
| Trial a candidate timing profile (volatile selection for a run) | | Y | | |
| Approve a candidate or return to an earlier approved profile revision (owner decision O4; playback stopped) | | Y (idle) | Y (idle) | |
| Start, stop, cancel a rehearsal observation run; select a candidate for evaluation; select or release a temporary rehearsal arrangement (owner decision O3) | | Y (idle for selection) | | |
| Reset learned timing | | | | Y (idle, confirmed) |
| Edit layers, per-layer gain, timing behaviour and fallback of a draft; audition-only gain, mute and solo | | | Y | |
| Capture, generate, interpret intent (AI) | | | Y | |
| Publish, activate, setlists, storage, export, restore, settings, diagnostics | | | | Y |

Rehearsal playback is therefore not a creative capability: nothing is generated, edited or published from REHEARSAL, and PERFORMANCE can neither learn nor change a profile.

## 5. Domain model and identity

| Entity | Purpose | Key invariants |
|---|---|---|
| Library | All songs on the appliance, shared by every setlist | Appliance is authoritative; bytes stored once |
| Setlist | Ordered collection of references to songs (flat for raw USB imports); setlists may share songs without being identical | Used for live shows and practice; follows the latest published revision of each song; the played show is an activation-time build (§5.3) |
| Song | Reusable unit with one or more related audios (imported and/or created) and the cues built from them, plus title and creative intent | Used alone for rehearsal and creation; no automatic timeline or playback at song boundary |
| Cue | One operator-triggered musical event | One GO launches one selected cue instance |
| Layer | One or more prepared audio segments with timing, gain, channel mapping, start/stop behavior | No independent pedal action needed; belongs to a cue instance |
| Asset | Immutable audio bytes, source capture, analysis or rendered material | Stable content identity; integrity and provenance recorded |
| Recipe | Versioned musical intent and validated synthesis/FX instructions | Editable in CREATIVE only; never required to play a published cue |
| Sound source | An instrument definition (§8.5.5) or a synthesis profile (§8.8.3): a catalogue entry describing an available source of sound and its declared capabilities | Engine-independent; a factory instrument is a managed asset, never part of a published build |
| Musical layer | One instrument's authored or generated contribution within an arrangement revision (§8.6.1) | Stable identity across compatible edits; the creative-side counterpart of a playback layer; disabling never deletes its recipe or stem |
| Rendered stem | Immutable audio of one generated musical layer | An asset; reused by bytes, never regenerated, when its layer is unchanged (§8.6.3) |
| Musical profile | Optional song-level musical context: character, tonal centre, scale, mode or pitch collection, strategies, tension (§8.7.3) | Advice with confidence and operator overrides; never forces one tonality; not required |
| Creative Session | The authoring workspace for one song or provisional song draft, holding cue slots, captures, takes, jobs and references to candidates (§8.10.2) | Owns no audio; never an approved or published arrangement; interruptible and resumable; bounded by the storage policy |
| Cue slot | An authoring target in a session: stable identity with optional name, position, role and intent | Never playable and never a cue until the operator explicitly makes it one; capture order is not performance order |
| Capture | One finalised, bounded GO–STOP recording (an immutable source asset with channel and timing metadata) | Failed or interrupted recordings are not captures; temporary until explicitly retained or protected |
| Take | A capture filed as one alternative of a cue slot or provisional passage (§8.10.2); generated results are *candidates*, not takes | Never replaced or deleted silently; one capture may serve several slots as source |
| Arrangement revision | Editable cue/layer relationship and behavior | Cannot mutate published revision |
| Published performance build | Immutable resolved manifest plus required audio | All required files present, protected, offline-playable; *accepted, not implemented (ADR 0040): pins effective layer gains and the approved timing profile revisions it uses* |
| Timing profile *(accepted, not implemented, ADR 0040)* | Versioned, learned evidence and interpretation of how the band plays a song or passage (§8.12) | Separate from musical material and from live timing state; approved revisions are immutable and retained; a candidate is never approved by observation alone |
| Timing behaviour *(accepted, not implemented, ADR 0041)* | Per-layer class FREE_RUNNING, PULSE_FOLLOWING or BEAT_SYNCHRONISED with an approved degradation strategy (§7.5.7) | Part of the approved arrangement; never an intrinsic property of an instrument; never changed silently |
| Live timing state *(accepted, not implemented, ADR 0038)* | Volatile tempo, phase, confidence and timing state of the current run (§7.5.3) | Never persisted by PERFORMANCE; discarded at the end of the run, a mode change or a song change |
| Device profile | Observed device identity, physical-channel mapping, supported rates/capabilities | Explicitly qualified; stable identity, not volatile ALSA card number |
| Export profile | Selection of what a setlist export preserves: **Full project backup** or **Performance backup** (§11.4.2) | Defined by the appliance; never inferred from the target media |
| Backup archive | Versioned, portable, self-describing container written to a separate backup device (§11.4.3) | Integrity-checked; never an automatic import source; never confused with a root-only setlist stick |
| Export receipt | Appliance-held evidence that one immutable revision and asset closure was written and verified, with profile, time and result (§11.4.5) | Bound to the exported revision; never inherited by a later revision; evidence of a past verification, not of the medium's present state |
| Appliance config | System policy and defaults (YAML) | Validated, revisioned, safe to roll back |

### 5.1 Identity and USB compatibility

- A raw USB import is still a set of audio files at the root of the device. No subdirectories, manifests, database, naming changes or phone required.
- Numeric prefixes with 1, 2, 3, 4 or more digits order numerically as current contract specifies; non-numbered filenames use the existing alphabetic rules. Mixed names, equal numeric prefixes, casing, Unicode and duplicate filenames must retain a deterministic, tested tie-break, not an accidental filesystem order. Confirm exact existing algorithm in code before implementation.
- Every raw imported file becomes a logical one-layer cue on Bus A. Preserve the existing USB behavior including idle/deferred activation.
- For enriched arrangements, reference immutable content by stable ID plus cryptographic content digest; filenames remain operator-friendly labels, not reliable identifiers. Identical bytes may be reused across song/cue revisions. A changed file under the same name is a different asset and must not silently replace published content.
- When re-importing a USB set with renamed/replaced files, show proposed associations, ambiguous matches and missing references in MANAGEMENT; require explicit resolution for authored compositions. Never infer a match from title alone.
- Publication owns/protects every required imported asset even if its original USB cache is later evicted. Implement a shared content store or separately accounted immutable copies/references; there must be no dangling references or double-counted space.
- A song may contain zero cues, one cue, or many. Silence between and within cues is valid; no need for a file covering an entire song.
- The root-only import workflow is unchanged by export and restore. An ordinary import stick is read-only to Cue, needs no manifest and no display interaction, and Cue never writes back to it. A backup device is a different, explicitly selected, writable medium holding a versioned Cue archive; an archive is never treated as a setlist stick and a setlist stick is never offered as a backup target (§11.4.3, A55).
- A setlist may mix USB-derived, creative-only and composite cues. Publishing is not required for the legacy simple USB workflow; successful verified import already creates its playable snapshot.

### 5.2 Activation policy (proposed explicit distinction)

Two setlist operating profiles:

1. **USB-only (default on existing installations):** existing root-only import, automatic activation while idle, defer while playing. Does not depend on display or published creative store.
2. **Prepared show:** an explicitly selected published revision on local storage. New USB insertion may stage/import, but must not replace the show, reorder its cues or change asset bytes without explicit idle selection. Reboot restores the selected published version silently, even with no USB attached.

Profile switching is an idle management action and persists atomically. Active performance does not switch from one profile to another because a USB stick is inserted or removed. If the selected build is corrupt, missing, or incompatible, report NOT READY; allow deliberate selection of a valid previous build or USB-only mode. Do not silently switch to a different performance plan.

### 5.3 Songs, setlists and authority (ADR 0017 Accepted 2026-12-20; ADR 0020 Proposed)

- The appliance is authoritative. A show owns copies of all of its audio and needs no stick on stage. The setlist stick is only an import source and is never written; created audio is not exported to it. Backup goes to a separate, explicitly confirmed device (§11.4); restoring from it brings songs back into the library and never activates a show by itself.
- A stick imports as one-cue songs named after its files; grouping files into songs is done in MANAGEMENT. Created layers are anchored to imported audio by content digest: an identical stick re-attaches them automatically; any renamed, replaced, added or removed file is staged and needs an explicit reconcile. Import is allowed in every mode (bounded, silent, never interrupting a cue); in the prepared-show profile a staged setlist goes live only by explicit apply while idle.
- Rehearsal and creation work on one song (the same engine plays a temporary setlist of it); live shows and practice work on a setlist.
- Setlists follow the latest published song revision. The played show is an immutable build resolved when the setlist is activated, so a published song change reaches it only through explicit activation while idle.
- Setlists and songs are managed from MANAGEMENT: deleting a setlist keeps its songs; deleting a song is blocked while any setlist references it; the appliance reclaims only disposable data automatically and never removes songs when space is short (§11.2, ADR 0020).

## 6. Performance contract

### 6.1 State and commands

Proposed high-level states (map onto existing core rather than introduce an unrelated state machine):

| State | Meaning |
|---|---|
| NOT_READY | No verified playable set, missing/incompatible device, or unresolved prerequisite |
| READY | A specific cue is armed; silence; GO permitted |
| PLAYING | One logical cue instance active, possibly several layers including scheduled starts |
| STOPPING | Normal release/fade in progress; remaining delayed starts canceled |
| COMPLETE | End of set; no wrap; PREVIOUS can arm last cue |
| ERROR | Failed cue/session; no automatic restart; show cause and recovery |

| Command | READY | PLAYING | STOPPING | COMPLETE / NOT_READY |
|---|---|---|---|---|
| GO | Validate required dependencies, start armed instance once | Ignore (default) | Ignore | Reject safely |
| STOP | No-op | Cancel pending starts; stop all active layers using configured behavior | Force hard stop of in-appliance audio if necessary | No-op |
| NEXT | Arm next logical cue or COMPLETE per existing rule | Ignore | Ignore | Existing boundary behavior |
| PREVIOUS | Arm previous logical cue, no wrap | Ignore | Ignore | COMPLETE arms final cue; NOT_READY rejects where needed |
| RESET | Arm first cue; no play | Ignore | Ignore | Arm first if valid |

Commands must be serialized so racing GO/navigation, import or mode transitions cannot select or start the wrong cue. Repeated key presses, stale events, reconnected devices, button hold and lost-sync events retain current protective behavior. A failed start must not leave orphan layers or advance the set.

### 6.2 Stop and advancement semantics (requires owner sign-off)

Important distinction: fixed content naturally completes, whereas a loop needs a deliberate ending. Retain legacy STOP semantics for raw USB cues (abort and re-arm, no auto-advance); natural completion arms the next cue without starting it.

For **prepared show cues**, proposed normal workflow:

- Finite cue: natural completion arms next; operator STOP early cancels/re-arms same cue by default.
- Operator-ended cue (any required indefinite layer): STOP is normal musical termination, performs the authored release, then arms next without starting it.
- A prepared finite or indefinite cue may explicitly specify its normal STOP completion policy (re-arm same vs arm next). Default as above, visible in authoring preview and operator status. No hidden dependence on filename, instrument or current layer.
- A second STOP during STOPPING is an immediate local audio abort and re-arms the interrupted cue; it is not a gesture needed for routine operation. Runtime errors and emergency aborts never imply successful completion. Hardware downstream tails may remain audible.
- A cue may not move its queue cursor until its logical termination is acknowledged; no new GO during fade. A failed release must be bounded and fail safe to silence. No automatic next playback.
- Rehearsal repeat: after normal completion PREVIOUS re-arms just-played cue; after STOP that re-arms, GO repeats. RESET and direct idle selection support longer rehearsal jumps.
- Default no cross-cue overlap, no GO-to-transition while playing. Intra-cue overlaps are supported. Cross-cue crossfade is a separate future ADR and is not needed for initial creative scope.

This is a deliberate, limited extension of the original stop/re-arm rule. Alternative for review: use re-arm after every STOP and require explicit NEXT even for loops; simpler state contract but less ergonomic live. The coding agent must not adopt either as an undocumented behavior change.

### 6.3 Physical controls

Logical command interface is hardware-neutral. Retain existing keyboard mapping (F1 GO, F2 STOP, F3 PREVIOUS, F4 NEXT, F5 RESET, subject to repository check) for testing. Initial three-pedal candidate:

| Pedal | Performance | Creative capture |
|---|---|---|
| Left | PREVIOUS (or NEXT if rehearsal testing favors it) | Audition selected candidate only when explicitly armed |
| Center | GO | START CAPTURE / GENERATE according to clearly selected workflow |
| Right | STOP | STOP the active foreground operation (capture, live generation, audition or selected foreground generation); never a background job or the pending queue |

This physical mapping is provisional, not a new device requirement. Both NEXT and PREVIOUS plus RESET must remain available without combinations via controller UI idle navigation, separate HID controls if available, or the test keyboard. The core command contract is independent of the hardware layout. Screen should show contextual pedal function; STOP is stable across modes. If the display fails, GO and STOP remain sufficient for linear operation, and any configured physical navigation continues to work. No routine operation should depend on multi-press, chord, long-press or tempo tap gestures. Existing optional navigation long press may remain backward compatible.

### 6.4 Layer lifecycle

Baseline authored layer types:

| Type | Contract |
|---|---|
| One-shot | Play prepared finite audio once |
| Loop | Play approved segment, repeat at validated loop points until finite count/duration or STOP |
| Intro–loop–outro | Optional intro once, sustain loop, release/outro on normal stop; no new interpretation |
| Fixed-offset layer | Start at an explicit offset on shared cue clock, subject to cancellation |
| Silent period | No output; permitted within a cue or while awaiting GO |

Layer parameters: start offset, source bounds, playback type, loop region/count/duration, pre-rendered or deterministically applied crossfade, relative gain, destination bus, required flag, stop behavior, bounded release duration. Initial implementation can support all layers as required; optional layers are a future explicit feature, never a reason to silently omit sound.

- No loop that requires live riff, tempo or note recognition in PERFORMANCE. *(Refinement accepted by ADR 0038: this stands for riff and note recognition; the bounded rhythmic reference observation of §7.5 is the only exception.)*
- A note or rhythmic phrase is not automatically aligned to a band that changes tempo. During authoring, identify tempo-sensitive material; choose short operator-triggered phrases, free-running/non-rhythmic loops, or explicitly agreed click-synchronized arrangements if ever supported. No hidden auto-warp. *(Accepted, not implemented, ADR 0041: timing-sensitive material may instead be an approved FREE_RUNNING, PULSE_FOLLOWING or BEAT_SYNCHRONISED layer with an authored degradation strategy, §7.5.7; adaptation is never hidden: it is part of the approved arrangement and visible in authoring and status.)*
- An indefinite required layer keeps the cue active until STOP, even when all finite layers have finished.
- A finite cue completes only when required scheduled starts and layers have ended, including in-engine tails. If an essential layer fails, abort whole cue, show fault and re-arm safely.
- STOP before a delayed layer begins cancels that start permanently for this instance.
- Loop points should be auditioned and discontinuities tested; use prepared crossfades or suitable edits to avoid audible clicks. The same asset can be used with different approved behavior.
- For normal release, fade or play prepared outro with a strict max duration (proposed default maximum 10 s, configurable within qualified bounds); no indefinite tail. On engine error/device loss, stop/release resources as quickly as possible.
- Delay offsets and loop timing use one audio sample clock / frame timeline, not independent timers in the phone or unsynchronized player launches. Render all necessary alignment/resampling before publication where possible. *(Accepted, not implemented, ADR 0038: musically relative scheduling is expressed against the shared musical clock of §7.5.3, which is an interpretation layered on this sample timeline; it never replaces it.)*
- Perform should consume approved bytes plus deterministic playback operations only (mix, delay, loop, gain, fades). No synth/plugin/ML dependency in the performance hot path. *(Accepted, not implemented, ADR 0038 and 0041: plus, for layers that explicitly request it, an approved bounded timing transformation, §7.5.8.)*

### 6.5 Illustrative cue

One GO plays the USB intro on Bus A; the local piano joins 15 s later on Bus B, plays for 30 s, and ends. A local synth texture starts at cue start on Bus B and loops until STOP. At 60 s the USB sample ends naturally, but the logical cue remains PLAYING. Whenever the band is ready, STOP begins a six-second synth release; then the next cue is armed silently.

```yaml
# Illustrative proposed manifest; not a current Cue config file.
schema_version: 1
cue_id: cue-intro-01
title: Intro with distant piano and evolving texture
completion: all_required_layers_finished
stop_completion: advance_after_normal_release
layers:
  - asset_id: asset-imported-intro
    bus: samples
    offset_ms: 0
    playback: {type: one_shot}
    gain_db: 0
    stop: {type: fade, duration_ms: 250}
  - asset_id: asset-piano-render
    bus: atmosphere
    offset_ms: 15000
    playback: {type: one_shot}
    gain_db: -9
    stop: {type: fade, duration_ms: 500}
  - asset_id: asset-texture-render
    bus: atmosphere
    offset_ms: 0
    playback:
      type: loop
      loop_start_frame: 0
      loop_end_frame: 576000
      crossfade_frames: 2400
      repeat: until_stop
    gain_db: -12
    stop: {type: fade, duration_ms: 6000}
```

Actual frame ranges and gains would be determined from validated rendered assets. The schema must specify sample rate, channel layout, bounds, digest and required status via the referenced manifest/asset records. All fields must be validated before activation; do not execute arbitrary user-supplied code or plugin paths from a manifest.

## 7. Audio I/O and processing

### 7.1 Output topology

| Logical bus | Contents | Initial physical mapping example | External treatment |
|---|---|---|---|
| samples | USB-imported/preproduced audio, including already mixed cues | USB playback channels 1–2 | Direct FOH/recording |
| atmosphere | Approved creative-derived sound | USB playback channels 3–4 | Optional external FX/pedals/processor, then FOH/recording |

Physical numbering above is a convention, not a guarantee about any given interface. Hardware may mirror monitor outputs, require saved standalone routing, expose different channel layouts or have fewer physical outputs. Probe actual capabilities and verify channel-to-jack mapping with test signals; no automatic assumptions.

- Use a single qualified multi-output USB interface and one coherent playback clock for composite cues. Design for replaceability and explicit channel maps, not a specific vendor SDK.
- A simple two-output device remains valid for USB-only cues. A prepared cue requiring two buses must be rejected when the required independent paths are absent. Do not silently mix Bus B into Bus A, downmix, choose internal speakers or switch interfaces.
- Allow explicit user choice of a different qualified mapping, while idle; display what changed and require verification. No audio test signal without operator authorization.
- Existing mpv+ALSA path is the baseline. Do not assume two independently launched mpv processes can reliably share an interface or achieve synchronized starts. A multichannel playback/mixer backend spike must prove shared device access, timing, stop, xruns, hotplug, error semantics and real routing before selecting architecture. Prefer a single synchronized stream, and avoid maintaining divergent behavior contracts across backends. Pre-render compatible PCM/stems when useful; retain distinct logical buses.
- Use a common qualified engine format (proposed 48 kHz, stereo 24-bit PCM assets, float processing internally; device-specific actual format). Explicitly convert off the performance path; no clock conflict or unannounced routing.
- Mix layers with headroom on each bus. Validate combined peaks, gain transitions and worst-case loop overlap, not only individual files. No implicit automatic compressor/limiter altering authored sound; prevent unsafe digital clipping through preparation and gain constraints. Any emergency protection must be documented, qualified and visible.
- Publish readiness only at evidence level achieved (device discovered vs channel mapping qualified vs output proven). Never imply physical sound was heard from ALSA discovery alone.
- Extra USB audio devices appearing mid-cue must not abort a still-present bound device; genuinely ambiguous selection blocks new GO unless an explicit qualified profile resolves it. Real device loss stops the active session; recovery does not start audio. Indeterminate enumeration errors are not proof of loss (PR #9 concern).
- External line outputs, FX input level/impedance, stereo/mono routing, ground/isolation and FOH gain staging require sound engineer verification. Pedals may need suitable line/instrument-level conversion. Preserve direct path for finished audio; external FX selection is optional and is not controlled by AI.

### 7.2 Inputs during rehearsal

Initial support: one isolated mono clean guitar or bass DI input, selected by the operator. Later: additional independently selected instrument and rhythmic/dynamic analysis inputs.

| Source | Possible analysis | Suggested use |
|---|---|---|
| Clean guitar DI | Stable pitches, note onsets, chords where confidence allows | Piano suggestions, harmony, constrained melodic material |
| Bass DI | Root notes, rhythmic contour | Low harmonic support |
| Kick/drum submix | Onsets, pulse, density | Sparse event placement, dynamics. *Accepted, not implemented (ADR 0038): a separately routed mono drum reference is also the rhythmic reference input of §7.5.4, observed in REHEARSAL and PERFORMANCE under the bounded exception; this is not capture* |
| Band submix | Relative energy/envelope | Density or level suggestions; not reliable isolated pitch transcription |
| Imported sample | Harmonic/rhythmic/texture analysis where supported | Complementary generated stem |
| Previously captured passage | Same analysis without repeated performance | Multiple interpretations from one take |

The audio input need not be routed directly to the output. Input capture/analysis is explicit in CREATIVE, disabled in PERFORMANCE. Never use the microphone or USB interface as accidental pass-through. Monitor the generated signal through the recording rig; dry input monitoring only via deliberate, qualified routes.

In BRØNN's rehearsal setup, the documented routing hub is the RME Digiface USB/TotalMix with SSL 18 as master clock, Scarlett 18i20 and Audient ASP800 integrated by ADAT, and P16 personal monitoring. Exact current analog sends and ADAT patch are to verify. Prefer separately routed analog line sends from existing rig to Cue, excluding Cue's own return, and distinct analog stereo returns to the rig. This leaves recording/monitoring and clock architecture intact. Do not connect ADAT or alter clocks just to achieve the first creative capture. Guard against feedback and clipping; confirm input/output levels and monitoring manually.

### 7.3 Attenuation-only loudness normalization

Goal: reduce unintended volume jumps in prepared USB samples, without altering originals or increasing quiet clips.

- Optional policy, off/by default unity for legacy compatibility until owner enables it. When enabled, measure integrated loudness (LUFS) and true peak (dBTP) offline during import/prepare using a qualified measurement implementation. Store source digest, measured values, algorithm/version, computed gain and policy revision. No destructive rewrite or extra normalized full-file copy.
- Proposed exploratory defaults: target -18 LUFS, maximum -2 dBTP; verify against the band/FOH. These are not a universal live standard.
- For valid measurements and zero initial user gain: applied gain in dB = min(0, target_lufs - measured_lufs, peak_ceiling_dbtp - measured_dbtp). Always non-positive. Finite measurement required; silence and invalid/too-short readings marked unmeasurable rather than arbitrarily amplified or normalized.
- Example: measured -12 LUFS and -0.5 dBTP => min(0, -6, -1.5) = -6 dB. Measured -23 LUFS and -5 dBTP => 0 dB. This is attenuation-only and cannot make quiet clips louder.
- Explicit per-asset/cue enable or bypass; explain gain before committing. Preserve relative dynamic intent; matching isolated LUFS values does not guarantee perceived matching live contexts.
- Creative stems have individually authored gain/balance and combined bus headroom; do not independently normalize every texture to the same loudness. Use analysis as advice, not a mechanism to make an atmospheric layer dominant.
- Gain policy changes are idle-only and staged; active published show pins its effective gains and policy revision. Re-publish or intentionally activate a new validated revision to change them. New USB-only defaults apply under the existing idle activation contract, not mid-cue.
- If a policy mandates valid measurement/peak ceiling and analysis is missing, flag and block affected publication (or explicit reviewed override); never pretend an unknown peak has been verified. Do not remeasure active/playing assets in PERFORMANCE. For an explicitly enabled USB-only policy, bounded loudness measurement of a newly staged import is permitted while silent as part of import validation; defer new measurement work while audio is playing, and do not activate the new set until its policy is satisfied.
- Separate configurable playback attenuation from hardware/FOH gain; no uncontrolled global amplification or claim of hearing safety. Measure/report digital levels and final bus peak budgets.

### 7.4 Creative stereo spatialization

Stereo is an additional dimension of musical expression, not merely an output format. The atmosphere bus (Bus B) is a stereo field in which generated layers have position, width, depth and movement. Centred, narrow and static sounds remain valid and are the default; the engine must not force every layer to move or to occupy the full image. This section states requirements and bounds on behaviour. **Parameter names, panning law, algorithms, effect framework and numeric bounds are implementation decisions** that follow investigations I08–I11 and accepted ADRs (proposed ADR 0021 for basic placement and ADR 0028 for advanced processing; they are separable).

#### 7.4.1 Spatial capabilities

| ID | Requirement |
|---|---|
| SP-01 | Each generated layer has independent placement in the stereo field. Static positions include left, centre, right and intermediate positions. |
| SP-02 | The model distinguishes **panning a mono source** (placing it) from **adjusting an existing stereo source** (width and balance). Width and balance are independent of position. |
| SP-03 | Slow, bounded spatial movement is available per layer, with explicit type, depth and rate; movement is optional and off by default. |
| SP-04 | Note- or event-dependent placement is supported (e.g. register-dependent or alternating placement). Alternating or randomised placement is deterministic and applies only where explicitly selected; randomness uses a recorded seed (§8.4). |
| SP-05 | Stereo delay, stereo reverb and spatial ambience are available as effects; ping-pong delay and other qualified spatial effects are optional additions. Wet/dry balance is a parameter. |
| SP-06 | Different instruments or layers inside one recipe have independent spatial settings. |
| SP-07 | Defaults are conservative: no extreme hard panning and no intrusive movement unless the operator chooses it. |
| SP-08 | A centred, narrow, static layer is always a valid recipe; no capability may require movement or full width. |

Illustrative arrangements (descriptive intent, not a schema): (A) a centred low drone with a slowly moving upper texture; (B) sparse piano slightly left of centre with distant bell-like responses to the right; (C) a relatively narrow melodic layer with a wide, evolving atmospheric synth; (D) several complementary textures occupying different parts of the field without competing with the musicians.

#### 7.4.2 Preparation, not performance

| ID | Requirement |
|---|---|
| SP-10 | All spatial behaviour (placement, movement, width, delays, reverb, stereo relationships) is prepared in CREATIVE and **rendered into approved stereo assets before publication**. |
| SP-11 | PERFORMANCE reproduces the approved arrangement using only approved bytes and the deterministic operations of §6.4 (mix, delay, loop, gain, fades). It requires no local AI inference, random creative modulation, live audio analysis, real-time generation, connected smartphone or additional pedal operation. |
| SP-12 | Looping assets preserve coherent stereo movement across loop boundaries: movement phase, delay and reverb state are continuous at the seam, or the asset is prepared (e.g. rendered over an integer number of movement periods, or with a prepared crossfade) so that both channels are continuous. |
| SP-13 | Configured stops and release tails terminate correctly on both channels within the bounded release (§6.4). A tail may not remain on one channel after the other has ended unless that is the approved result. |
| SP-14 | One GO starts the complete logical cue regardless of how many stereo layers or spatial behaviours it contains (§1.2, item 5). |

#### 7.4.3 Routing and compatibility

| ID | Requirement |
|---|---|
| SP-20 | Bus A (imported and preproduced setlist audio) and Bus B (approved creative and atmospheric audio) are independent stereo buses (§7.1). The independent physical L/R mapping of **both** buses is verified per device profile with test signals before a prepared cue is admitted (Qualification gate). |
| SP-21 | The original stereo image of imported finished material is preserved by default. Bus A is never automatically widened, panned, remixed or spatially modified. |
| SP-22 | Attenuation-only normalization (§7.3) applies one gain to both channels of a stereo asset, so it preserves left/right balance. Per-channel or mid/side gain correction is not part of normalization. |
| SP-23 | Stereo-required material is never silently reduced to mono. A mono FOH configuration or mono external FX chain requires an explicitly selected and verified routing, or a separately prepared compatible version of the asset. A cue whose required stereo routing cannot be satisfied is refused before any audio starts (§7.1), with no unintended mono or alternative output. |

#### 7.4.4 Musical and operational quality

| ID | Requirement |
|---|---|
| SP-30 | Peak and headroom validation is performed **per channel and for the combined bus**, including worst-case loop overlap and release tails. A stereo effect that raises one channel above the other's peak is a validation finding, not an automatic gain change. |
| SP-31 | Movement is smooth: validation identifies discontinuities in level, position or phase (within and across loop seams) as findings before approval. |
| SP-32 | Controlled **mono audition** is available in CREATIVE so the operator can judge mono compatibility without changing the stored asset or the routing used in performance. |
| SP-33 | Unacceptable phase cancellation is detected or identified in preparation (for example mono-sum level loss beyond a configured bound) and reported with the affected layer. The bound is an investigation outcome (I11), not a fixed number here. |
| SP-34 | The essential musical contribution of a layer should survive listening from different positions in the room (including off-axis and mono-summed). Judging this is a band decision (§13.3); the software only reports the measurable indicators. |
| SP-35 | Spatial behaviour is explicitly auditioned and approved, per layer and as a composite cue, before publication. Approval binds exact bytes and settings (§11.3). |
| SP-36 | Stereo effects add dimension without making Cue a distraction; defaults and limits (SP-07) serve that aim. |

#### 7.4.5 Operator control

| ID | Requirement |
|---|---|
| SP-40 | The dedicated controller (§10) lets the operator inspect and manually adjust each layer's position, width, movement type, depth and rate, spatial effects and wet/dry balance, independently of AI. Manual edits are validated against the same bounds as AI proposals. |
| SP-41 | The local AI interpreter (§9) translates spatial intent into these supported, validated parameters and never writes outside them. |

These are proposed user-facing concepts, not a prescribed schema.

### 7.5 Adaptive musical timing (owner direction of 2026-12-27; Accepted in ADR 0038, 0039, 0040, 0041)

*Specification and architecture only. Nothing here is implemented, selected, installed or qualified. Mechanisms, numerical limits and hardware facts are separated from the owner-directed requirements in §7.5.1. Every statement of capability below is subject to its ADR being Accepted and to qualification.*

#### 7.5.1 What is settled and what is not

| Class | Content | Where recorded |
|---|---|---|
| **Owner-directed functional requirements (settled direction; do not need a mechanism to be understood)** | BRØNN does not perform against a click track. Cue follows the band. No click track and no manual BPM entry in ordinary operation. Cue estimates tempo and pulse from suitable audio input and adapts approved tempo-sensitive material as the band plays. It estimates as early as practical and benefits from repeated rehearsals. Learning never silently rewrites approved creative material. Performance reliability outranks sophistication of adaptation. Not all layers follow musical timing. Per-layer gain is adjustable. The operator needs no complex pedal combinations | D23 to D27 (§15.1) |
| **Owner decisions O1 to O8 (approved 2026-12-27, PR 29 review)** | Bounded rhythmic analysis in PERFORMANCE as a narrow exception (O1); REHEARSAL as a distinct mode (O2); temporary selection of approved but unpublished material (O3); profile approval while playback is stopped (O4); logical timing persistence contracts without gating V4.3 (O5); attenuation-only layer gain (O6); the adaptive qualification gate (O7); no invented tempo at openings (O8). Recorded in §15.3, V2-DECISIONS and the ADRs | §15.3, [V2-DECISIONS](../V2-DECISIONS.md) |
| **Accepted architectural decisions (ADRs 0038 to 0041, Accepted by the owner on 2026-12-27; contracts only: nothing implemented, qualified or authorised for stage use)** | The limited boundary exception, the shared musical clock, the REHEARSAL mode, the timing profile lifecycle and approval authority, the three timing behaviour classes, authored degradation, gain concepts, backup and retention meaning. Dependency structure and the corrected acceptance order: §15.4 | ADR 0038 to 0041, P21 to P24 (§15.2) |
| **Mechanism choices awaiting investigation (undecided)** | Beat and tempo estimation, tracking, learning method, time stretching, stem or segment representation, persisted schema | I28 to I33, I37 |
| **Hardware-dependent qualification (operator-run)** | Reference routing and feed composition, latency, worst-case CPU, thermal and xrun behaviour, musical quality, the band without a click | I34 to I36, A122 to A124 |
| **Numerical limits** | Tempo range, correction rates, phase bounds, time on last-known-good evidence, recovery time, layer counts, CPU budgets | **No value is proposed.** Each is a qualified bound set by measurement (§7.5.9) |

#### 7.5.2 The performance boundary, reconciled (proposed)

The existing prohibitions have legitimate reliability reasons and are neither deleted nor ignored. The refinement separates what stays prohibited from one bounded capability admitted as a **deliberate, limited exception**. ADR 0038 is Accepted (owner, 2026-12-27) on the basis of decision O1: the prohibitions of §1.2, §6.4 and SP-11 remain as written and are amended only by this one exception, and `AGENTS.md` carries the matching amendment. Acceptance is a contract, not an implementation, a qualification or stage authorisation. The exception **does not permit**: generative AI, musical composition, instrument rendering or generation, persistent learning, any timing profile modification, unbounded analysis or unqualified processing combinations. Loss of timing evidence or processing capacity degrades gracefully and never compromises the established playback and STOP guarantees.

| Still prohibited in PERFORMANCE | Bounded capability admitted by ADR 0038 (PERFORMANCE and REHEARSAL) |
|---|---|
| Live generative composition | Lightweight rhythmic reference observation |
| AI inference | Estimation of pulse, tempo and beat phase |
| Live harmonic interpretation for creating new music | Bounded adaptation of explicitly approved timing-sensitive layers |
| Instrument synthesis or creative rendering | Deterministic fallback when timing evidence becomes unavailable |
| Autonomous cue triggering | Volatile tracking state scoped to the current performance |
| Automatic song navigation or unapproved section transitions | |
| Persistent learning (it belongs to REHEARSAL, §8.12) | |
| Mutation of published content | |
| Unbounded background analysis | |

PERFORMANCE therefore plays approved rendered bytes plus deterministic playback instructions plus, **only for layers whose approved timing behaviour requests it**, an approved timing transformation driven by the bounded musical clock. A cue with no timing-sensitive layer is exactly what it is today. ADR 0024's rule that audio input and analysis are creative-only is amended only for the rhythmic reference (ADR 0038); capture, retention of recordings and every other analysis stay creative-only.

**Reproducibility has two meanings and they are different.** *Identical approved assets*: the bytes are byte-identical across restore, backup and activation, and unchanged. *Identical live output under different band tempos*: not expected. The live output is a deterministic function of the approved bytes, the approved timing profile revision, the authored parameters, the software version and the timing evidence trace, so a recorded or simulated trace reproduces it, but two performances at different tempos legitimately sound different.

#### 7.5.3 The shared musical clock (a contract, not a technology)

Nine things are distinguished and never conflated; **no single BPM value and no single confidence indicator** stands for them, and **a learned tempo profile never establishes the current beat phase of the band**:

| # | Concept | Nature |
|---|---|---|
| 1 | Audio sample clock | Deterministic; the foundation of all engine scheduling (ADR 0019); the capture and the playback streams each have one (§7.5.11) |
| 2 | Monotonic elapsed time | Never steps backwards; used for freshness, timeouts and bounded durations, never to place a musical event |
| 3 | Estimated tempo | Evidence-based, uncertain, may change gradually; may come from a reliable live estimate or an **eligible timing prior** (§7.5.5a); a prior is never a measurement |
| 4 | Observed pulse | The periodic events actually heard on the reference, before interpretation as tempo or phase |
| 5 | Estimated beat phase | Evidence-based; harder than tempo; may be unavailable while tempo is available; **a prior never supplies it** |
| 6 | Authored musical anchor | An explicit, approved point of a cue or section (§8.12.3) against which musical position is defined |
| 7 | Provisional GO-derived anchor | An anchor created by the operator's GO where authored (§7.5.10); an operator-provided reference, not proof that the band is in phase |
| 8 | Timing confidence | Reported **separately for tempo and for phase**, and for the anchor kind; drives the timing state (§7.5.6) |
| 9 | Evidence freshness | The age of the latest usable observation; stale evidence is not tracking evidence (§7.5.12) |

Musical position relative to an anchor is derived from 5, 6 or 7 and is never inferred from tempo alone.

The musical clock is an **additional, bounded interpretation** and never replaces sample-frame scheduling. **All timing-sensitive layers of one cue follow the same musical clock; no independent estimator exists per instrument.** The clock supports: tempo estimation; pulse and beat-phase estimation; confidence reporting; gradual tempo change; small phase corrections; acquisition, tracking, loss and recovery; half-time and double-time ambiguity; slow tempos; sparse rhythmic input; fills and irregular patterns; pauses and silence; variable signal quality.

The clock must **not** assume constant tempo; four-four time; that every drum transient is a beat; that the loudest instrument is the clock; that a detected event establishes the correct subdivision; or that musical position can be inferred reliably from tempo alone. Steady tempo estimation and precise beat alignment are different claims; the operator is never shown false precision (§10.2 shows guidance, not decimals).

#### 7.5.4 The rhythmic reference input

An **explicit rhythmic reference input**: the normal starting point is a separately routed mono drum reference from the rehearsal rig or FOH. Candidate sources: kick; kick and snare submix; a selected drum submix; another sufficiently reliable rhythmic reference. A complete multitrack drum feed is not required. The contract:

- Operator-selected input; replaceable USB audio interface; independent Bus A and Bus B stereo outputs preserved.
- **Excludes Cue's own audio return** (feedback and self-triggering are prevented by routing, verified by a test the operator authorises, not assumed) and is never passed through to any output (no direct monitoring, no accidental pass-through).
- Signal presence is distinct from reliable musical timing. The input reports **present, absent, clipping, insufficient level and insufficient confidence**, and loss.
- **Rehearsal rig:** the existing RME Digiface USB, TotalMix and recording architecture is preserved; prefer a separately routed analogue send to Cue; no change to the main recording clock, no ADAT connection or clock change to obtain this input; no network.
- **Performance:** the FOH requirement is one suitable drum-reference line-level feed into Cue.
- Physical channel, level, feed composition and latency are qualification items (I36, A123), not assumptions. §7.2's capture inputs for creative work are unchanged and remain CREATIVE-only.

#### 7.5.5 Opening cues and early estimation

Cue may have to start before the drummer has established a measurable pulse. This is a **fundamental limitation**: no software can reliably infer the current tempo before there is sufficient musical evidence, and Cue cannot align a first note retrospectively. Three situations:

| Situation | Behaviour (proposed) |
|---|---|
| **A. The band is already playing** | Acquire rhythmic evidence before GO where possible; use a sufficiently confident current estimate; begin the cue according to its authored timing and anchor contract |
| **B. The cue starts with the band** | Use an **eligible timing prior** (§7.5.5a: an approved profile; in REHEARSAL only, also an explicitly selected eligible candidate) as the initial tempo estimate; start without a lengthy acquisition period; refine as evidence arrives; apply bounded, smooth correction |
| **C. The cue starts before the band** | Use an explicitly approved opening timing strategy; free-running atmospheric material may start immediately; learned timing information may be used where appropriate; tempo-sensitive events wait, or use an authored, musically tolerant opening |

If a timing-sensitive opening has no **eligible tempo source** (neither a reliable live estimate nor an eligible timing prior), or a layer needing phase has neither measured phase nor an authored provisional anchor strategy, that layer or cue is **refused as not ready, or follows an authored fallback** (owner decision O8). Cue never silently invents a BPM, never presents an unreliable estimate as established timing, and has no hard-coded starting tempo.

**Opening by layer class** (a refinement of §7.5.7; one cue may mix classes, and each layer is decided on its own):

| Layer class | What it needs to begin | When it lacks it |
|---|---|---|
| `FREE_RUNNING` (dark drones, evolving textures, ambient noise, slowly developing atmospheric effects) | Nothing from the musical clock | Begins; is never needlessly stretched or resynchronised, by any estimate |
| `PULSE_FOLLOWING` (pulsating synthesiser textures, repeating atmospheric elements, rhythmically tolerant motifs) | An **eligible tempo source**: a reliable live tempo estimate **or** an eligible timing prior (§7.5.5a), where its authored opening and fallback contract permits it | Authored fallback or not ready; once begun it adapts gradually as reliable observations arrive |
| `BEAT_SYNCHRONISED` (rhythmically precise piano notes, trumpet phrases, rhythmically articulated strings) | **Both** (1) an eligible tempo source (as for `PULSE_FOLLOWING`) **and** (2) sufficiently reliable **measured beat phase**, or an explicitly authored and approved **provisional anchor strategy** (§7.5.10). Neither alone suffices: a tempo estimate or prior without phase is insufficient, and a GO-derived anchor without a tempo source is insufficient | Refused as not ready, or follows its authored fallback according to its importance; never started on tempo alone, nor on a GO anchor alone |

#### 7.5.5a Timing sources and their eligibility

| Timing source | REHEARSAL | PERFORMANCE |
|---|---|---|
| Reliable current live estimate | Allowed | Allowed |
| Explicitly selected and eligible **candidate prior** | Allowed | **Forbidden** |
| Eligible **approved** timing prior | Allowed | Allowed when **pinned to the selected published revision** |
| Invented or default tempo | Forbidden | Forbidden |

A timing prior (approved, or in REHEARSAL a candidate) is **eligible** only when all of these hold: it belongs to the selected song or passage; (for a candidate) the operator explicitly selected it for evaluation; its revision and provenance are known; it satisfies the applicable confidence, freshness and safety requirements; and the arrangement permits the corresponding opening strategy. A candidate is subject to **the same qualified timing and processing safety constraints as an approved profile**; selecting it never lowers one, and a candidate that would not be ready as an approved prior is not eligible. Every prior provides **tempo only, never beat phase**; all phase and provisional-anchor constraints of §7.5.10 apply unchanged.

Candidate use is explicitly initiated, restricted to REHEARSAL, temporary, scoped to the selected evaluation run, identified to the operator as **candidate timing**, and isolated from the active and published performance revisions. Ending the evaluation, leaving REHEARSAL or a restart clears the selection. Approval and publication are separate explicit operations, and an approved profile enters PERFORMANCE only through the immutable publication and activation workflow (§8.12.5).

#### 7.5.6 Timing states and safe degradation (proposed domain states, not protocol values)

| State | Meaning | Allowed behaviour of timing-sensitive layers |
|---|---|---|
| Not required | The cue has no timing-sensitive layer | Unchanged playback |
| Acquiring | Evidence is being collected, no usable estimate yet | Only what the opening strategy authorises |
| Using timing prior | The tempo estimate comes from an eligible timing prior (an approved profile; in REHEARSAL also a selected candidate, shown as candidate) | Bounded, as authored; supplies no phase |
| Tracking | Live evidence is sufficient | Bounded adaptation |
| Low confidence | Evidence degraded | Bounded hold of the last estimate for a qualified time, then fallback |
| Reference lost | No usable reference | Authored fallback strategy begins |
| Fallback active | The approved degradation strategy is running | Only the authored behaviour |
| Recovering | Evidence returned | Gradual return, only if the authored contract allows it |
| Not ready | A timing prerequisite is not met before GO | GO refused; nothing starts |

- Tempo and phase are never snapped when the estimator changes its opinion. Corrections are smooth and bounded; the bounds for permitted tempo variation, rate of tempo correction, phase correction, time on last-known-good evidence, recovery and processing cost are **qualified, not invented** (§7.5.9).
- Every timing-sensitive arrangement carries an **approved degradation strategy** per timing-sensitive layer (ADR 0041). **Never silently:** continue indefinitely at an incorrect fixed tempo; mute an essential required layer; substitute an unapproved arrangement; change a layer's timing class; trigger another cue; advance the song position.
- **Reconciliation with ADR 0018 and required-layer failure.** An authorised fallback is the contract working, not a failure, and cue termination, completion and advancement follow ADR 0018 unchanged. If an essential requirement cannot be met and no authored strategy covers it, the cue stops safely with its authored bounded release; this is treated like the existing required-layer failure: it is never a completion, it re-arms the same cue and advances nothing.
- **Recovery never starts audio.** A recovery of confidence never triggers an omitted cue, never starts a cue, and returns to adaptation gradually and only where the authored contract allows it.

#### 7.5.7 Per-layer timing behaviour

Three proposed logical classes (names are provisional; the operator sees plain words):

| Class | Meaning | Suitable for | Readiness |
|---|---|---|---|
| `FREE_RUNNING` | Independent of the musical clock; uses the deterministic sample timeline | Textures, drones, sound effects, ambient layers | Needs no reference input |
| `PULSE_FOLLOWING` | Responds to estimated pulse or tempo; bounded adaptation; exact beat phase not required for every event | Evolving atmospheres, sustained elements, loosely rhythmic sound | Needs a tempo estimate or an approved prior |
| `BEAT_SYNCHRONISED` | Requires tempo and beat-phase evidence; event placement follows the shared clock | Explicitly rhythm-sensitive phrases and motifs | Stronger readiness and fallback requirements |

Timing behaviour is **not an intrinsic property of an instrument type**: a piano may be free-running (isolated atmospheric sounds), pulse-following, or beat-synchronised (a rhythmic motif); a synthesiser or drone with rhythmic modulation may need musical timing. Cue **recommends** a class from the layer's musical role; the operator can inspect and **override** it on the management device before approval; explicit operator intent outranks automatic inference. Timing behaviour belongs to the approved arrangement and cannot change silently, in particular not in PERFORMANCE. Existing arrangements and every raw USB cue are `FREE_RUNNING`.

#### 7.5.8 Approved material and adaptive playback

The architecture keeps **pre-rendered approved audio** as the initial implementation direction. Investigated, not selected: prepared independent layer stems; source-relative timing metadata; beat-relative anchors; bounded pitch-preserving time stretching; timing-sensitive playback segments; pre-rendered alternatives where appropriate; a mixed approach in which only selected stems are adaptive (I32, I33, I34). No stretching algorithm or library is chosen; no live synthesiser, sampler or generative engine enters PERFORMANCE; a deterministic event-based rendering alternative may be evaluated separately and is not implicitly approved.

- **The original approved stem bytes remain immutable.** Timing transformation is an explicitly approved *playback operation*, never regeneration or modification of the asset, and never creates a new asset in PERFORMANCE.
- Adaptive playback must preserve pitch, stereo relationships and authored gain; keep stable loop boundaries; keep acceptable attacks and articulation; avoid audible jumps; preserve STOP and release semantics; and stay within bounded latency and processing demand.
- Source-relative timing metadata and beat-relative anchors are derived annotations of an unchanged stem (a "reprocessing of an existing stem" class of §8.6.3 at most), never a new musical performance.

#### 7.5.9 Workload classes and the resource contract

| Workload class | Priority | Notes |
|---|---|---|
| 1. Real-time audio playback (including STOP) | Highest, never degraded for another class | Deadlines, xruns, dropouts |
| 2. Lightweight rhythmic observation | Suspendable, degradable | Never competes with class 1 |
| 3. Musical clock estimation | Suspendable, degradable | One shared clock |
| 4. Approved layer timing transformation | Bounded per adaptive layer | Combined with free-running layers |
| 5. Controller and health functions | Bounded | Display and pedal USB traffic |
| 6. Rehearsal observation accumulation | REHEARSAL only; volatile; idle-time commit | Never during an active write window |
| 7. Offline analysis | Never while playback is active | Creative or maintenance |
| 8. Creative generation | CREATIVE only | ADR 0025 isolation |
| 9. Persistent storage operations | Under shared admission | ADR 0020, ADR 0036 |

Playback and STOP responsiveness take precedence over learning, estimation and adaptation quality. Timing observation must be suspendable or degradable without compromising essential playback; **a resource shortfall never downgrades into an unapproved musical fallback** (it triggers the authored fallback, or refuses readiness). Readiness limits name the *supported combinations* of cues, layers, hardware and transformations; unlisted combinations are not ready. The measurable contract investigates (I35, A124): CPU including single-core saturation; worst-case processing time; audio buffer deadlines; xruns; thermal behaviour over prolonged operation; RAM and swap; input and output latency; estimator cost; cost per adaptive layer; combined adaptive and free-running layers; simultaneous Bus A and Bus B; display and controller USB traffic. No GPU, no AI and no network in the real-time timing path. The existing V2 quality targets (§13.1) are preserved; any change is a documented, owner-approved proposal.

**Resource protection comes before adaptive playback, not after it.** Two stages, in this order (ROADMAP V6T0 and V6T5):

1. *Minimum safeguards before any experimental adaptive playback on the OptiPlex.* Timing observation and adaptive transformation are suspendable and degradable independently of playback; STOP and USB setlist playback are shown to survive a stopped, hung or crashed timing worker (simulated first, then once on the OptiPlex, operator-run); an unsupported combination is refused as not ready; and the experiment is explicitly enabled, never default.
2. *Complete qualification before adaptive Performance operation is enabled* (A119, A124, owner decision O7): workload isolation, stress, thermal soak and the supported-combination measurement, covering **simultaneously** USB setlist playback, generated atmospheric playback, adaptive instrument layers, rhythmic input analysis, ZenPad communication, HID control and STOP handling. Failure or overload of the timing subsystem never compromises ordinary playback or the operator's ability to stop.

**Stage readiness has four independent levels**, and failing a higher level never invalidates a lower one: (1) the existing V1 stage readiness (USB setlist playback; unchanged by this work); (2) V2 operation with free-running generated cues (needs no timing capability); (3) V2 operation with adaptive timing (needs the owner-approved supported configuration, owner decision O7); (4) a qualified combination of adaptive processing, layers and audio interface (listed, never assumed). A failure to qualify adaptive timing does not unnecessarily invalidate an otherwise supported appliance configuration.

#### 7.5.10 Tempo, phase and musical anchors

**Tempo is not phase.** *Tempo* describes the speed of the musical clock; *phase* describes the position within it. An eligible timing prior (approved or, in REHEARSAL, a selected candidate) or a reliable tempo estimate says how fast the band plays; it does not say where the beat is, and a candidate prior is no different from an approved prior in this. A **GO-derived provisional anchor** establishes an operator-declared provisional musical position; it does **not** establish tempo and does not prove that the band is in phase. Only measured beat phase or an authored anchor places events, and a `BEAT_SYNCHRONISED` layer needs an eligible tempo source **and** (measured phase **or** an authored provisional anchor strategy): never tempo alone, never a GO anchor alone.

**GO-derived provisional anchors.** A GO-derived anchor declares a provisional *position*, never a tempo: a `BEAT_SYNCHRONISED` layer that uses one still needs an eligible tempo source (§7.5.5).

- *When permitted.* Only where the cue explicitly authors it, for named layers, in the approved arrangement, together with the approved fallback of §7.5.12. Never a default, never inferred, never created in PERFORMANCE from an unauthored cue. Cue never triggers a cue; the operator's GO is the only trigger.
- *How represented.* As an anchor of kind **provisional**, with the evidence kind "operator-declared" distinct from "measured", its own freshness, and no tempo or phase confidence of its own. The display shows "provisional", never "tracking" (§10.2). The operator's GO is a reference the operator provides, not proof that the band is in phase.
- *How measured evidence replaces it.* When observed beat phase becomes sufficiently reliable the layer corrects toward the measured phase by **bounded, smooth correction** under the qualified correction bounds (§7.5.9); the anchor then becomes measured. The provisional anchor never becomes "measured" by waiting.
- *If reliable observations do not arrive.* After a qualified time the provisional anchor expires and the layer follows its authored fallback; it is never held indefinitely and never kept at a fixed tempo.
- *If measured phase substantially disagrees with the provisional anchor.* Within the correctable range the layer converges smoothly; beyond the qualified disagreement bound it does **not** chase: it follows the authored fallback of that layer. Other layers of the cue are decided on their own.
- *Never:* an abrupt phase jump; uncontrolled catch-up playback; retroactive triggering of events whose musical time has already passed. Missed events are omitted as authored, not played late. A late acquisition of phase lets a layer enter only at its next authored entry point that is still in the future, and never starts another cue.

#### 7.5.11 Input and output clock relationship

- **Timestamping.** Every rhythmic observation is timestamped on the capture stream's sample counter, never on wall-clock arrival time, and mapped to the playback sample timeline through the declared clock relationship below.
- **Clock relationship.** Capture and playback must have a **known** relationship. Preferred: a qualified full-duplex audio interface whose input and outputs run from one hardware clock. Two unsynchronised devices (capture on one, playback on another) have drift and an unknown, changing offset; that configuration is a distinct, separately qualified case, and where drift is not measured and bounded it is **not** qualified for phase.
- **Latency.** Capture latency, processing latency and output latency are measured per qualified configuration (I36, I35), reported, and compensated by measured values, never assumed; variable latency is a finding.
- **Interface suitability.** The replaceable USB audio interface profile records whether its full-duplex clock relationship and latencies are qualified; a different interface is a different qualification, and no cue behaviour changes with it otherwise.
- **If a reliable phase relationship cannot be established,** Cue **does not claim that beat-synchronised operation is supported** on that configuration: `BEAT_SYNCHRONISED` layers are refused (not ready) or follow their authored fallback. **Tempo-only adaptation (`PULSE_FOLLOWING`) may remain available when independently qualified.** A configuration with no timing-sensitive layers is unaffected.

#### 7.5.12 Failure behaviour (deterministic, per layer)

The resulting behaviour is decided **per layer** from its class (§7.5.7), its authored fallback (ADR 0041) and its importance (essential or optional, as required layers of ADR 0018). No single global fallback is applied to the whole arrangement, and a failure of one layer's timing never changes another layer's class or stops a layer that does not depend on it.

| Situation | Timing state (§7.5.6) | Free-running layer | Pulse-following layer | Beat-synchronised layer |
|---|---|---|---|---|
| Missing rhythmic input at song start | Not ready, or acquiring | Plays | Starts only on an eligible timing prior, else authored fallback or not ready | Not ready or authored provisional anchor strategy, else authored fallback |
| Reliable tempo, unreliable beat phase | Tracking tempo, phase unreliable | Plays | Adapts to tempo | Not satisfied: refused or authored fallback; never started on tempo alone |
| Late acquisition of beat phase | Recovering | Plays | Continues | Enters only at the next authored future entry point; no retroactive events |
| Stale observations | Low confidence, then reference lost | Plays | Bounded hold of the last estimate for a qualified time, then authored fallback | Authored fallback sooner; stale evidence is never tracking evidence |
| Significant disagreement with the learned profile | Low confidence | Plays | Live evidence leads within bounds, otherwise authored fallback; the profile is never rewritten | Same; never snaps |
| Temporary rhythmic ambiguity (half-time, double-time, fill, pause) | Low confidence | Plays | Holds within the qualified bound; never doubles or halves silently | Holds within the qualified bound, then authored fallback |
| Input overload or clipping | Reference unreliable | Plays | Authored fallback | Authored fallback |
| Resource exhaustion | Observation degraded or suspended first | Plays; STOP and playback precedence unchanged | Authored fallback, never an unapproved musical fallback | Authored fallback |
| Loss, then reacquisition of confidence | Reference lost, then recovering | Plays | Gradual return only if the authored contract allows | Returns only at an authored future entry point; never starts audio or an omitted cue |

An *essential* layer whose requirement cannot be met and has no authored strategy stops the cue safely with the authored release, treated as the required-layer failure of ADR 0018 (§7.5.6).

**Composition of conditions.** The rows above are individual conditions. A beat-synchronised layer's usable beat phase (current, trusted, within its own anchor bound) is a prerequisite of every outcome that has it follow, lead, enter or return: a favourable situation (agreement with live evidence, recovery) never stands in for a failed prerequisite, and the row "reliable tempo, unreliable beat phase" then applies. Tempo and beat evidence have separate freshness (beat evidence is as old as the beat), and a pulse-following layer needs tempo only.

#### 7.5.12a Owner decisions on adaptive-timing behaviour (approved 2026-12-29, PR 42 review)

Explicitly approved by the owner; accepted requirements, each marked with what is implemented (register: [V2-DECISIONS](../V2-DECISIONS.md)).

- **OD-V5T-1 Optional-layer fallback coverage (owner, 2026-12-29).** Every optional timing-sensitive layer has complete authored fallback coverage for every applicable timing failure situation. Optional does not mean that arbitrary omission, muting or substitution is permitted.
- **OD-V5T-2 Missed musical events (owner, 2026-12-29).** A missed musical event is never played retrospectively or triggered at an arbitrary later position: the authorised fallback applies, or the cue fails when an essential requirement cannot be satisfied.
- **OD-V5T-3 Beat-synchronised re-entry (owner, 2026-12-29).** Beat-synchronised re-entry is permitted only at explicitly authored future entry points and only on sufficiently reliable timing evidence; unsupported return strategies are refused. No additional re-entry capability is required in V5T.
- **OD-V5T-4 Fixed-duration adaptive loops (owner, 2026-12-29).** Fixed-frame-duration adaptive loops remain unsupported and are refused at admission until their implementation and qualification are explicitly addressed.
- **OD-V5T-5 Shared musical anchor (owner, 2026-12-29).** A cue has ONE shared provisional musical anchor position. Individual layers keep independent authorisation, expiry, disagreement tolerance and fallback policy.
- **OD-V5T-6 Tracker evidence requirements (owner, 2026-12-29).** The future musical timing tracker must supply sufficiently reliable musical-position (beat phase) evidence alongside tempo estimates; tempo alone is insufficient for beat-synchronised execution. This is a capability requirement, not a technology selection: no estimator, library or algorithm is approved by it.
- **OD-V5T-7 Optional-layer execution failure (owner, 2026-12-29).** An optional-layer execution failure does not automatically terminate the whole cue. Unaffected layers continue where the affected layer has an authorised degradation strategy, safe isolation of that layer is established, continued execution stays within admitted resource bounds and the required silence or termination acknowledgements are known. Where execution safety or silence cannot be established the existing controlled cue failure and termination contract applies. PR 41 safety guarantees are not weakened and no new production executor capability is introduced in V5T for this.

### 7.6 Per-layer gain and combined headroom (ADR 0041, Accepted)

#### 7.6.1 Three different gains

| Concept | Nature | Stored? |
|---|---|---|
| 1. Attenuation-only loudness normalisation (§7.3, ADR 0022) | Opt-in, never amplifies, one gain per asset | Recorded per asset, pinned in a published build |
| 2. **Authored layer balance** | A creative, per-layer dB value of the arrangement | Yes, part of the arrangement revision; pinned (effective value) into the published performance |
| 3. **Temporary audition monitoring level** | Audition-only gain, mute and solo | Never stored |

They are never merged or reinterpreted, and they are separate from cue-level gain, output bus gain and external audio interface and FOH gain. **Owner decision O6: layer gain is attenuation-only.** The operator may reduce a layer, raise a previously attenuated layer back toward unity (its original rendered level), and mute or disable a layer through the applicable arrangement workflow; the operator may **not** amplify a layer beyond its original rendered level through this control. No hidden makeup gain and no automatic amplification exist anywhere in the path.

#### 7.6.2 Authored layer gain

- A logical per-layer parameter in dB, bounded above by unity (no amplification) and below by a qualified value, adjustable independently for each enabled layer (examples: reduce the trumpet, bring the piano slightly forward, keep strings behind the guitars, reduce a drone without changing the balance of the others).
- Supported by intuitive management-device controls (§10.4); temporary audition-only gain, mute and solo are separate from persistent arrangement edits and are shown as such.
- A gain change alone needs a mix rebuild (§8.6.3 class 1) and **never regenerates unchanged stems**; layer identity is stable and editing is non-destructive.
- Approval pins the effective gains into the immutable performance revision. **No operator-facing gain modification of an already active published arrangement in PERFORMANCE**, and no uncontrolled live automatic gain adjustment.

#### 7.6.3 Combined headroom and peak validation

Validation covers the combined bus: authored gains, pinned normalisation gains, worst-case loop overlap, release tails (SP-30), and **the peak changes that timing adaptation can cause** (an adapted layer may peak differently from its original). Violations are findings reported before approval, never automatic gain changes. The adaptation extremes used for validation are the qualified bounds of §7.5.9, so headroom qualification (A124) includes the adaptive extremes.

## 8. Creative workflow

Creative Mode is a rehearsal tool. A creative session is scoped to a song or cue and can reuse an existing imported sample or a recorded musical passage. It does not implicitly create a track for the whole song.

### 8.1 Standard end-to-end workflow

1. Start in PERFORMANCE; rehearse the currently selected set.
2. When idle, explicitly enter CREATIVE on the dedicated controller.
3. Select song and cue, or create a new draft cue. Existing published revision remains immutable.
4. Choose input(s), test the input meter/route without sending unrequested sound, or choose an existing asset. Define intended musical role, target sound, density, pitch relationship, dynamic behavior and where the cue belongs.
5. Choose capture-first (initial supported path) or live experimentation (optional qualified path); arm the session using the screen. Show precise pedal meaning.
6. Press GO on the pedal to begin bounded capture and, if selected/qualified, real-time generation. No requirement to interact with the touchscreen while playing.
7. Play a passage with the band. Press STOP to stop capture/generation; finish allowed effect tails, finalize the source and candidate safely. In capture-first mode, STOP finalises the capture; under the immediate rendering policy (§8.10.7) the already-selected offline recipe/render job is then queued as a **background** job and it must not cause playback.
8. Inspect the captured passage, detected notes and resulting recipe. Audition a candidate explicitly, using the same intended output bus and appropriate audition level. Stop using pedal.
9. Iterate creatively by modifying the recipe, asking for alternative interpretations or manually changing parameters. Reuse the capture/analysis when appropriate rather than making another recording.
10. Define layer playback: finite/loop/intro-loop-release, timing, output bus, gain, how STOP ends it. Combine USB and creative layers if desired.
11. Audition the complete composite cue with the band in rehearsal, including loop seam, delayed starts, silence, stop behavior and handoff to standby.
12. Save and approve selected version. Publish a performance revision, explicitly activate it when idle, and return to PERFORMANCE.
13. Rehearse with the same performance manifest, engine and pedal interaction used during a concert. If changes are needed, start another draft; never modify the running/published arrangement in place.

### 8.2 Capture-first vs live experimentation

| Workflow | During pedal GO → STOP | After STOP | Priority |
|---|---|---|---|
| Capture-first | Record selected source, no generation required | Analyze, synthesize/render, audition | First implementation and always-available creative fallback |
| Live experimentation | Record selected source and render audible provisional texture via qualified low-latency processing | Finalize captured output, optionally re-render offline and audition | Later capability, must pass hardware checks |
| Existing asset | No capture necessary; explicit generate action can use selected asset | Analyze/render/iterate offline | Early creative feature |

The foot pedal controls the **armed creative operation**, not arbitrary AI chat or background jobs. GO initiates capture/qualified generation; STOP acts on the **active foreground operation only** (§8.10.8: capture, qualified live generation, audition, or an explicitly selected foreground offline generation) and does nothing when there is none. An ordinary background render, or a pending job, is never the target of STOP; it is cancelled only by the explicit management-device commands of §8.10.8. Explicit UI action can start offline jobs without pedal when working from existing material. GO while capture or audition is active is ignored. No automatic audition or publication at job completion. Camera/microphone of phone not used by default.

Creative state example: IDLE → ARMED → CAPTURING (and optional LIVE_GENERATING) → FINALIZING → ANALYZING/RENDERING → CANDIDATE_READY → AUDITIONING → CANDIDATE_READY → APPROVED. Failure/cancel from every long-running state returns to a specific safe state with no audio. Bound jobs by time, input bytes, output bytes, CPU/memory and cancellation lifetime. All long work asynchronous relative to control plane. At most one foreground capture/audition and initially one heavyweight creative render/analysis job. Progress and cancel status must be shown. Which operation holds the **foreground** is part of the state model and is defined in §8.10.8; it is never inferred from CPU use or from audio being rendered.

Rehearsals that capture several passages in a row use the creative session model of §8.10 (planned or exploratory, immediate or deferred rendering) and retrospective listening uses §8.11; the single-cue workflow above is the special case of one slot with immediate rendering.

### 8.3 Sound vocabulary

The aim is expressive range, not an engine tied only to doom drones.

| Family | Example sounds |
|---|---|
| Clean melodic | Felt/piano pings, bells, sparse plucked notes, gentle counter-melody |
| Synth | Warm pad, slowly evolving drone, pulse, low harmonic support |
| Organic | Bowed/string-like texture, breath-like sound, transformed captured guitar |
| Processed | Granular, reversed, stretched, filtered or modulated textures |
| Harmonic | Sustained chord tones, octave/fifth support, restrained lead motif |
| Silence | No contribution when it would compete with the band |

Each recipe may contain multiple instrument/layer blocks. For each define source and interpretation, musical role, pitch/register mapping, note density, time behavior, envelope, sound/instrument, effects, stereo width, relative gain, randomness seed, confidence handling and candidate duration.

Start with a small curated palette of licensed/offline instruments and effects, in which sampled instruments are first-class (§8.5; e.g. one simple synth, a sampled piano, sampled trumpet and cello, EQ/filter, delay and reverb). Expand only when it creates value. The system does not need a general plugin marketplace, proprietary plugin UI or DAW session support. Store licenses/provenance and version of every shipped instrument/sound asset.

Each layer block also carries its stereo placement and movement (§7.4). Potential behaviors: note-following; octave relationship; sustained harmonics; sparse note selection; bounded call-and-response; constrained arpeggio/lead motif; dynamics/energy response; slowly evolving textures; non-tonal effects. A sustained atmospheric layer and sporadic piano may come from the same source with independent behavior rules. The system must not force all output into a common wave, pitch-follow mode or density. **A lead-like texture can exist without seeking to become the band's lead instrument**: limit note density, upper-register intrusion, prominence and duration, audition in context, and let musicians approve exceptions.

### 8.4 Audio interpretation and uncertainty

- Begin with single-instrument clean DI recordings; estimate monophonic pitch/onsets and stable note segments, then qualify polyphonic detection offline. Low-tuned guitar, distortion, power chords, bends, noise and overlapping instruments can produce false notes. Never assume transcription is exact.
- Derive note-event/feature data with confidence and timestamps. Where unclear, discard or flag events, ask for clean input or allow operator to set root/key/scale/range (§8.7: a scale is optional, never assumed). An unrecognized chord must not become a confidently invented melody.
- Candidate implementations: conventional DSP for basic pitch/onsets/envelope and offline lightweight transcription such as Spotify Basic Pitch as an experiment. No required model or framework until target benchmark and dependency/license review. These are implementation candidates, not current supported features.
- An optional note/event preview should let the operator remove spurious notes or adjust simplified pitch/scale choices without needing a DAW. Keep manual control low-complexity; raw detailed MIDI editing may remain external.
- A captured take can be analyzed independently from source audio routing. It is the derived events/texture or explicitly chosen recorded sound that should be heard, not unintended dry pass-through.
- Creative dynamic response may be recorded into a stem; it is not repeated against live input during a show. A dynamic strategy that depends on actual real-time intensity is a creative preview behavior only unless rendered into a deterministic approved result.
- Keep source capture, feature cache, recipe and output identity separable. Rendering must be reproducible to the extent supported (seed, algorithm/engine/instrument versions, input digests and settings recorded). Exact performance reproduction relies on the approved audio bytes, not rerunning the recipe with an assumed identical result.

### 8.5 Sampled instruments and the factory instrument library

*Owner-directed refinement of 2026-12-25. A functional and architectural contract, proposed in ADR 0033 (Proposed). It selects no sampler, format or library, and installs nothing.*

#### 8.5.1 Sound sources are first-class

The creative architecture MUST accommodate, through one sound-source concept (§8.6.1): sampled acoustic instruments; conventional and advanced synthesisers (§8.8); sample-based textures; processed captured audio; hybrids of acoustic and synthetic sound design; and non-tonal sources. Sampled instruments are first-class capabilities, not an exception to a synthesis-only model. The target quality is suitable for rehearsal, recording and eventual live musical use: authentic recordings, expressive dynamics, natural attacks and releases, and instrument-specific playing characteristics matter. Band approval of sound quality is a human decision (§13.3).

#### 8.5.2 Format and rendering technology (investigation, not decision)

SFZ is the preferred initial sampled-instrument format **to investigate** and sfizz the preferred initial Linux-native headless rendering candidate **to evaluate**. Neither is an accepted technology decision. Candidates are evaluated in isolation, before and independently of any selection (§8.9). Investigations I18 (software) and I19 (hardware) cover: native Debian compatibility; headless offline rendering; SFZ opcode and extension compatibility; several simultaneous instruments; velocity layers; round robins; articulation selection; sustain and release handling; sampled legato where genuinely supported; dynamic expression and modulation; stereo and mono sources; CPU, RAM and rendering throughput on the OptiPlex; resource isolation from Cue Core and the playback path (with I07 and I14); and licensing and reproducible provisioning.

An SFZ instrument is not automatically compatible with every SFZ sampler. Proprietary ARIA or Sforzando extensions and unsupported instrument functionality MUST be accounted for per instrument and surfaced as a capability limit, never ignored. The appliance MUST NOT require Wine, a proprietary desktop environment, a cloud service, an online licence check or a proprietary sampler application.

#### 8.5.3 Free-only factory library

The initial library uses **freely available, legitimately licensed assets only**. No paid library, subscription, commercial trial or time-limited instrument is a prerequisite of V2. Commercial instruments may be listed as non-binding future quality-upgrade candidates and are never purchased or depended on.

Researched candidates (a curated *target*, not a guarantee that each will qualify). Licences and sources below are the researcher's starting points and are **re-verified per asset at provisioning time (I20)**; none is relied on until then. "Verified" means checked against a project page on 2026-12-25; it is not legal advice.

| Candidate | Intended musical role | Source location (starting point) | Licence status | Known qualification concerns |
|---|---|---|---|---|
| Salamander Grand Piano (full-resolution edition) | Acoustic grand piano | SFZ edition catalogued at sfzinstruments.github.io (pianos) and github.com/sfzinstruments/SalamanderGrandPiano | Creative Commons Attribution 3.0 stated on the SFZ project page (verified); attribution required | Full-resolution footprint is large; confirm opcodes and release samples under the chosen renderer; attribution must be carried in the catalogue |
| Ivy Audio Piano in 162, SFZ edition | Character, close-miked piano (an "upright-like" colour is to be judged by ear) | Listed at sfzinstruments.github.io/pianos (Ivy Audio, about 4.9 GB) | Vendor states free for personal and commercial use (verified); the exact licence text and redistribution terms are to be verified | Footprint; redistribution terms decide whether the appliance may be provisioned from a prepared medium; mic positions and pedal samples |
| VSCO 2 Community Edition | Open and muted trumpet (explicit core requirement), French horn and other brass, strings, woodwinds, tuned percussion, organ | Versilian Studios (versilian-studios.com); SFZ shipped with the project | To be verified (the project is understood to be released under a public-domain-style licence) | Which trumpet articulations are real samples (open, straight and Harmon mutes) versus none; sustain and legato quality; per-instrument round robins; simulated filtering MUST NOT be presented as a sampled mute |
| Versilian Community Sample Library (selected instruments) | Tuned percussion, plucked and unusual acoustic instruments, string harmonics, bowed psaltery | Versilian Studios (versilian-studios.com) | To be verified (understood to be public-domain-style) | Uneven instrument quality and metadata; select by audition, do not install wholesale |
| Karoryfer x bigcat Cello | Solo cello | Karoryfer Samples (shop.karoryfer.com); catalogued at sfzinstruments.github.io (strings) and sfzlab.github.io/sfz-website | **Sources disagree** (CC0 on one catalogue; attribution requested on another); the licence file in the download decides | Licence ambiguity must be resolved before provisioning; sampled legato only where genuinely supported |
| Etherealwinds Harp II Community Edition | Harp and plucked textures | To be established in I20 | To be verified | Source location and version provenance are unconfirmed; release and noise handling |
| Dave Choir, SFZ edition | Wordless choir and vocal textures | To be established in I20 | To be verified | Source location and licence unconfirmed; sustained-vowel looping quality |
| Selected Virtual Playing Orchestra instruments | Additional strings, brass and woodwinds | To be established in I20 | To be verified | Provenance verification is explicitly required before use; overlap with VSCO 2 CE |

Desired palette (target): acoustic grand and character upright piano; open trumpet; Harmon-muted and straight-muted trumpet; French horn and other suitable brass; solo cello, violin, viola and string ensembles; low woodwinds; pipe organ and harmonium or reed organ; vibraphone, tubular bells and other tuned percussion; harp and plucked instruments; wordless choir and vocal textures; bowed psaltery, string harmonics and unusual acoustic textures; conventional and experimental synthesiser sounds.

**Trumpet is an explicit core requirement.** VSCO 2 CE provides the initial open and muted trumpet candidates. Synthetic brass MUST NOT be substituted silently for a sampled trumpet, and simulated mute filtering MUST NOT be represented as an authentic sampled mute. **Identified gaps** (no qualified free source known): felt piano, harmonium, flugelhorn and any other instrument without a qualified free source. They remain gaps or future candidates and are listed as unavailable in the catalogue, never replaced silently.

#### 8.5.4 Qualification of instruments

A later, explicit process evaluates each instrument by technical validation **and** subjective musical audition, and keeps these distinct: successful sample loading; correct rendering and articulation behaviour; resource suitability; licence suitability; musical sound quality. It provides clean audition WAV files rendered from original reference phrases at comparable playback levels without unnecessary effects. Where several libraries supply the same instrument they are compared and variants are kept only when they differ meaningfully in musical character. Larger libraries or higher bit depths do not by themselves indicate better quality. Audition is physical qualification (A61) and is never claimed by a software test.

#### 8.5.5 Capability catalogue

A **versioned instrument capability catalogue**, independent of any rendering engine or library format, describes each instrument logically (not a prescribed persistence schema): stable identity; display name and family; library source and version; licence, attribution and provenance; asset integrity information; installed footprint; availability and qualification status; supported note range; supported articulations; velocity and expression capabilities; sustain, looping and release characteristics; mono or stereo source characteristics. The engine and the validator use **declared capabilities**: a recipe or a layer edit that asks an instrument for something it does not declare (an articulation, a range, legato, expression) is refused or reported, not approximated.

#### 8.5.6 Provisioning

Provisioning is explicit, reproducible and idempotent, admitted only in MANAGEMENT while idle, and works on the physical appliance and for later recovery without internet access during normal operation. The transport (a prepared local medium or an explicit operator-run maintenance fetch) is deliberately undecided (I20). Sample libraries are never bundled into Git, the devcontainer or ordinary software releases. Normal start-up, rehearsal and performance NEVER download, update or replace instruments. Provisioning is transactional and records version, digest, licence and attribution. A missing, corrupt or incompatible instrument is reported with a stable reason and is never replaced silently by another sound.

#### 8.5.7 Independence and removal

Approved and published audio is independent of the instrument library: removing or replacing an instrument never affects playback of an approved asset. Removal is explicit, in MANAGEMENT, and first lists every draft, recipe and retained source that could then no longer be edited or regenerated. PERFORMANCE never loads a sampler or reads the library.

### 8.6 Non-destructive layer editing and selective regeneration

*Owner-directed refinement of 2026-12-25; proposed in ADR 0024 (extended). Implementation mechanism deferred (I21).*

#### 8.6.1 Model and vocabulary

A generated atmosphere is an editable arrangement of independent **musical layers**. These terms align with §5; they add no competing entity beyond the instrument definition and the musical layer.

| Concept | Meaning | Relationship to §5 |
|---|---|---|
| Sound source | An instrument definition (§8.5.5) or a synthesis profile (§8.8.3): the available source of a layer's sound | New; read-only to the operator |
| Musical layer | One instrument's authored or generated contribution, including musical behaviour, role, timing, gain, effects and placement | Creative-side layer of an *arrangement revision*; when rendered it becomes the stem behind a playback *layer* of the *cue* |
| Recipe | Versioned creative instructions for one or more musical layers | Existing |
| Rendered stem | Immutable audio of one generated layer | An *asset* |
| Composite cue | The complete arrangement one GO triggers | The *cue* |
| Published performance build | Immutable prepared playback representation | Existing |

Several layers may use the same instrument with different roles, settings, timing and processing. A layer keeps a **stable identity** across compatible editing operations (including disabling, re-enabling, gain and placement changes and regeneration), so references from candidates, locks and the AI remain valid.

#### 8.6.2 Operations (CREATIVE only)

Within the existing safe-state and mode admission rules the operator can: add an instrument layer; enable or disable a layer; remove a layer from a draft; re-enable a previously disabled layer; duplicate a layer where permitted; replace the instrument of a layer; adjust gain (§7.6), effects and stereo placement; inspect and override the recommended timing behaviour and approved degradation strategy of a layer (§7.5.7); inspect and audition one layer or the combined arrangement; lock and unlock a layer's performance; regenerate a selected layer; request an alternative interpretation of a layer; compare retained candidate arrangements; and revert to a retained earlier draft or candidate.

Disabling is non-destructive: it does not delete the recipe, the rendered stem or associated material. Removing a layer reference and permanently deleting its underlying asset are separate operations, and the second follows §11.2. Approved and published arrangements are immutable; editing one creates a draft and leaves the published revision untouched.

#### 8.6.3 Selective regeneration

Selective regeneration is a core requirement. Example: given a candidate with synth, cello and trumpet, the operator can disable the trumpet and generate a new piano layer **without regenerating** the synth or cello.

- **Unchanged layers reuse the original rendered audio bytes.** Producing similar audio by rerunning the same recipe is not reuse.
- Changes fall into four classes, which the system distinguishes: (1) changes needing only a **mix rebuild**; (2) changes needing **reprocessing of an existing stem**; (3) changes needing a **new musical performance**; (4) changes that **invalidate dependent processing**. A **gain-only or timing-behaviour-only change is a mix rebuild**: it needs no new musical performance and reuses the unchanged stems byte for byte (A115). Adding, removing or changing a layer may legitimately require rebuilding shared effects or the safety validation of the composite mix; this never silently regenerates unrelated musical performances.
- Layer-level generation provenance, parameters and **randomness boundaries** are stable so editing one layer cannot alter another.
- A cancelled or failed render leaves the previous usable draft intact.
- Performance need not use an independently rendered stereo stem per layer if another prepared representation satisfies the approved playback contract (ADR 0019). The mechanism is deliberately deferred.

#### 8.6.4 Locking and AI-assisted refinement

A **locked** layer's musical performance is preserved across later manual and AI-assisted generation requests; only the operator unlocks it or explicitly replaces it. AI-assisted editing operates through the **same validated draft-editing commands** as manual editing and can express constrained requests such as: keep everything except the trumpet; add sparse piano in the gaps; replace the trumpet with French horn while preserving the musical material where feasible; generate a different cello interpretation without changing the synth; reduce the prominence of the piano; preserve all locked layers. The AI may propose changes but MUST NOT silently alter protected layers, delete assets, approve content or publish arrangements (AI-12).

#### 8.6.5 Storage, archival and backup

Independently retained stems fit the existing creative and durable budgets (§11.1); unchanged audio is not duplicated between revisions; current drafts, approved assets, pinned alternatives and published builds keep their protection semantics; obsolete, disposable and unreferenced candidates remain under bounded automatic retention. A **full project backup** preserves the editable layer structure, recipes, retained stems and necessary creative dependencies to the extent the archive profile supports; a **performance backup** preserves what reproduces approved playback without the creative engine, an instrument library or an AI model. Where instruments or retained sources are unavailable after restoration, the limits on further editing or regeneration are reported explicitly. Restoring a playable published performance NEVER requires regenerating approved audio (§11.4).

#### 8.6.6 Performance boundary

Layer selection, editing, regeneration and instrument substitution are **not admitted in PERFORMANCE**: a concert consumes the explicitly activated, approved, immutable arrangement. No pedal combination is added for instrument editing. The same holds for layer gain, timing behaviour, fallback strategy and timing profiles: none is editable in PERFORMANCE, and REHEARSAL edits none of them (§4.2).

### 8.7 Musical context and harmonic interpretation

*Owner-directed refinement of 2026-12-25; proposed in ADR 0024 (extended) and ADR 0027. Generic to Cue, not genre-specific, although it is shaped by BRØNN's context (low tunings, drones, modal and chromatic material, deliberate dissonance).*

#### 8.7.1 Principle

Cue distinguishes **detected pitch, harmonic interpretation, musical context and creative intent**. Detecting a C does not establish C major. Detecting a C and G power chord establishes neither major nor minor. Cue MUST NOT silently impose major, minor or any other scale when the evidence is insufficient, MUST NOT automatically quantise or correct source material into a guessed scale, and MUST NOT present automatically inferred information as established fact below sufficient confidence. Chromatic material, deliberate dissonance, tonal ambiguity, modal harmony, pedal tones and changing tonal centres are valid musical input, not errors to correct.

#### 8.7.2 Four separate layers of information

1. **Source observations**: captured or imported audio; detected pitches; onsets and note durations; pitch stability; intervals and recurring pitch classes; dynamics and rhythmic density; timing and analysis confidence.
2. **Harmonic interpretation**: possible tonal centre; candidate scales or modes where justified; observed pitch collections; local harmonic variation; tonal ambiguity and uncertainty.
3. **Operator intent**: intended mood and contribution; optional explicit root or tonal centre; optional scale or mode; a custom permitted pitch collection; permitted harmonic tension or dissonance; desired density, register and prominence.
4. **Musical generation**: validated, instrument-specific behaviour constrained by the applicable context.

Operator intent outranks inference. Interpretation is advice carrying its confidence; observation is never rewritten by it.

#### 8.7.3 Song-level musical profile and precedence

A **song-level musical profile** (a logical concept, not a persistence format) may hold: intended musical character; optional tonal centre; optional scale, mode or custom pitch collection; default harmonic strategies; permitted harmonic tension; preferred density and register; analysis references; and confidence with explicit operator overrides. Songs are not required to declare a scale or key.

**Precedence: explicit operator constraints outrank automatic inference.** For each musical-context field (tonal centre, scale, mode or pitch collection, harmonic strategy, tension, density, register) the applicable value is the first available of:

1. an explicit layer-level operator constraint;
2. an explicit cue or passage-level operator constraint;
3. an explicit song-level operator constraint;
4. the applicable inferred musical context, ordered by specificity (passage before song) and then by confidence;
5. no harmonic constraint.

Precedence is applied **per field**, not per profile: an explicit tension setting does not discard an inferred observed pitch collection. An automatically inferred scale, tonal centre or pitch collection MUST NEVER silently override an explicit operator constraint, at any specificity: an explicit song-level scale outranks a conflicting inferred passage-level scale, which stays visible as advice. Inferred information keeps its source and confidence and remains advice. Incompatible combinations (for example an explicit scale that excludes an explicit custom pitch collection set at another level, or a strategy that needs a field nothing supplies) are detected and shown to the operator with both sources; the higher-precedence explicit value applies meanwhile and nothing is merged silently. Two conflicting explicit constraints at the **same** level are not resolved automatically: generation that depends on them is refused until the operator chooses. A song profile never forces all passages of the song into one tonality.

#### 8.7.4 Harmonic strategies

A bounded set of per-layer harmonic strategies is supported and developed incrementally (not all at once): direct note following; octave following; tonal anchoring; selected interval following; explicit scale-constrained generation; observed pitch collection; controlled dissonance; non-tonal generation. Where no reliable scale or tonal context exists, **observed pitch collections and constrained note following are the preferred initial safe strategies**. A scale is an optional constraint, not a mandatory input. Deliberate dissonance follows explicit creative intent and configured bounds and is never a side effect of uncertainty. A non-tonal layer is independent of scale information.

#### 8.7.5 Musical feel beyond harmony

The generation model also accounts for rhythmic placement, note density, dynamics and energy, attack and articulation, phrase duration, register, silence and gaps, harmonic movement, stereo placement and motion (§7.4), and the layer's foreground or background role. The operator can define whether an instrument follows the source directly, responds in the gaps, sustains independently or contributes a sparse complementary pattern. Cue can remain **musically silent** where it has no sufficiently confident or appropriate contribution. Not every layer reacts to every event. The band remains the primary musical authority.

#### 8.7.6 Input and analysis constraints

The capture-first strategy (§8.2) is preserved. The initial implementation prioritises analysis of a selected clean monophonic DI source or an existing audio asset and accounts for low tunings, bends, noise, power chords, distortion and ambiguous detection. Polyphonic chord recognition and richer interpretation remain subject to investigation and qualification (I06, I22). An operator-defined tuning or pitch context is supported instead of assuming standard guitar tuning. Fixture tests and later rehearsal captures evaluate musical behaviour. No analysis model, library or algorithm is selected by this section.

#### 8.7.7 AI responsibilities

The local interpreter may interpret musical requests, suggest a harmonic strategy, explain uncertainty and propose recipe changes. It MUST NOT invent confident source observations, select an arbitrary scale when tonality is ambiguous or bypass deterministic validation (AI-13). Manual creation and refinement remain possible with no AI installed, and PERFORMANCE is independent of live analysis and AI.

#### 8.7.8 Context changes after rendering

Musical context can change after a layer was rendered and locked. The rules, which apply equally to manual and AI-assisted operations:

- **Locked rendered stems remain byte-identical.** A change to the song, cue or passage context never regenerates, alters or replaces a locked layer, silently or otherwise.
- Each rendered layer records the effective context it was rendered under (§8.8.5). When the effective context later differs in a field the layer used, the layer is **flagged with the differing fields** as a potential incompatibility. The flag is advice, not an error, and nothing is regenerated because of it.
- The operator may **retain** the existing layer (accepting the difference) or explicitly **unlock and regenerate** it; only the layers the operator selects are regenerated.
- Unlocked draft layers that depended on the changed field are marked stale: this is the dependent-invalidation class of §8.6.3 and invalidates dependent processing without triggering regeneration of unrelated layers.
- **Approved and published material is immutable.** Changing the context of a published cue or song creates a draft; the published revision and its build keep their bytes (§8.6.2).
- **No AI operation may bypass these rules** (AI-12, AI-13): an AI proposal that changes context goes through the same validated commands and cannot unlock, replace, regenerate or silently invalidate a locked layer.

### 8.8 Advanced synthesis and the atmospheric sound palette

*Owner-directed refinement of 2026-12-25 (second). A functional and architectural contract, proposed in ADR 0033 (extended), ADR 0024 and ADR 0027. It selects no engine and installs nothing.*

#### 8.8.1 Synthesis is first-class

Advanced synthesiser-based sound generation is a first-class capability alongside sampled acoustic instruments (§8.5). The palette is not limited to basic oscillators or static sustained notes: wavetable, subtractive, FM, additive, granular-style, noise-based and resonant sources are all valid contributions of a **synthesis profile** (§8.8.3) if the qualified engine supports them. Synthesised and sampled sources participate in the same layer model (§8.8.5).

#### 8.8.2 Engine qualification (investigation, not decision)

Candidate engines, all free and Linux-compatible, to be evaluated by I23 (software) and I24 (hardware); **none is selected**:

| Candidate | Role | What is known (researched 2026-12-25) | Open points |
|---|---|---|---|
| Surge XT | Primary candidate | Free and open source under GPL-3 (verified on the project FAQ, which also states that sound made with it is the user's); large factory patch and wavetable set; factory templates stated as CC0 from release 1.3.1 | Licence of the full factory patch and wavetable set (not confirmed); whether the native engine or the `surgepy` Python bindings give a supportable headless offline renderer on Debian 13; surgepy packaging and API stability; determinism across versions |
| Yoshimi | Alternative or complementary candidate | Not verified in this research | Licence; headless operation; programmatic control; patch set; maintenance status |
| Cardinal | Future experimental candidate | Not verified in this research | Licence of the host and of each bundled module; headless rendering; stability; footprint |

Qualification MUST cover: fully offline operation; headless audio rendering without a desktop or DAW; compatibility with the existing Cue architecture (an engine is an isolated creative worker, never in the playback path, ADR 0025); CPU and memory consumption on the OptiPlex 9020; stereo rendering; programmatic preset and parameter control; factory preset and wavetable availability; licensing, including commercial use of rendered audio and redistribution of any provisioned asset; reproducibility and version pinning; engine failure isolation (a crashed or hung engine ends the render job and leaves the previous draft intact); and installation and recovery procedures. **One versatile, qualified engine is preferred to several partially integrated engines**; a second engine is admitted only for a gap the first cannot cover and with its own investigation evidence.

Surge XT's native engine and `surgepy` are to be evaluated as alternative headless integrations; neither is committed. Candidates are evaluated in isolation, before and independently of selection, and are not provisioned for production in order to be evaluated (§8.9). The engine's licence (for example GPL-3) constrains how Cue may link or ship it and is part of the assessment, because AGENTS.md requires an ADR for any new runtime dependency.

#### 8.8.3 Curated synthesis profile registry

A **synthesis profile registry**, independent of the underlying engine (like the instrument catalogue, §8.5.5), describes curated profiles by stable identity, display name, category, intended musical role, the bounded parameters it exposes with their ranges, the engine, engine version and preset or wavetable assets it currently resolves to, licence and provenance, and qualification status. A profile resolves to engine-specific parameters inside the engine adapter; replacing the engine changes the resolution, not the profile identity, and a profile that the new engine cannot reproduce is reported as unavailable, never approximated silently. The registry is a curated target, not a guarantee that each profile qualifies.

Initial categories (each to be represented by at least one qualified profile before it is listed as available):

- Dark evolving drones
- Organic analogue-style pads
- Eerie and spectral textures
- Metallic and industrial resonance
- Glass-like and crystalline textures
- Organ-like harmonic atmospheres
- Airy and noise-based textures
- Restrained melodic leads
- Subtle pulses
- Unstable and dissonant harmonics
- Warm and clean atmospheric textures

#### 8.8.4 Sound evolution

A profile supports **bounded, programmatic control** of: timbre and filter evolution; modulation and modulation speed; attack and release; harmonic complexity; dissonance and tension; density; stereo width and panning; gradual stereo movement (§7.4); pitch instability; reverb and delay; and dynamic evolution over time. Every parameter has a validated range and rate limit, so evolution stays bounded and loopable where a loop is authored (§6.4). Dissonance and tension follow the explicit harmonic strategies of §8.7.4 and are never a side effect of uncertainty. **Musical restraint** is a requirement: profile and recipe bounds limit level, density, register and prominence so that a layer does not compete with the band's instruments (§8.3, §13.3), and silence remains valid.

Evolution exists at two levels, so that the foundational palette does not depend on the advanced one. A **static synthesis profile** (V8) is a fixed profile whose evolution is *intrinsic* to its qualified preset (built-in modulation, envelopes and timbral movement) within the profile's bounds; the operator chooses the profile and bounded static controls. **Programmable evolution** (V9) is authored automation of parameters over time, bounded movement and modulation, extended expression and loop-seam and release continuity. The first never requires the second.

#### 8.8.5 One layer model for sampled and synthesised sources

Sampled instruments and synthesiser voices are both *sound sources* (§8.6.1) in the same editable layer model (§8.6) and support: adding, removing, enabling and disabling layers; locking approved layers; selective regeneration; per-layer level and spatial positioning; per-layer audition; independent selection of instrument and synthesis profile per layer; and preservation of unaffected layers during regeneration (unchanged layers reuse their stem bytes). For every synthesised layer the draft records, where applicable: engine and engine version, profile and preset identity, resolved parameters, wavetable and other asset references (with digests), the musical context applied (§8.7) and the random seed. Together with the stem digest this is the reproducibility record; **exact reproduction of performance relies on the approved stem bytes, not on re-running the engine** (§8.4). Regenerating with a different engine version produces a new candidate; it never replaces an approved or published stem silently.

#### 8.8.6 Creative intent

The creative intent interpreter (§9; optional) translates operator descriptions into **validated combinations of synthesis profiles, musical constraints and bounded synthesis parameters**. It MUST NOT require, and does not expose, the engine's full parameter space; requests that no qualified profile can satisfy are reported, not approximated (AI-14). Manual selection of profiles and bounded parameters remains possible with no AI.

#### 8.8.7 Performance contract

Synthesis rendering and creative generation occur only in CREATIVE. PERFORMANCE consumes approved rendered audio and depends on neither the synthesiser engine, its presets or wavetables nor AI inference; the deterministic playback contract (§6.4) is unchanged. Generated atmospheres keep their independent stereo routing from ordinary USB setlist audio (Bus A and Bus B, §7.1, A35 for the physical row).

#### 8.8.8 Managed synthesis assets

Synthesiser engines, presets and wavetables form a **managed factory-asset category** distinct from sampled instruments (§8.5), AI models, creative data and the USB cache, with an initial additional budget of **approximately 1 GiB** (configurable ceiling, §11.1). Provenance, licence, attribution, checksums and versions are tracked for each. All required assets are provisioned explicitly during installation or maintenance (§8.5.6 applies); **runtime downloads and network dependencies are prohibited**, and start-up, rehearsal and performance never fetch, update or replace them. Installed synthesis assets are never evicted by cache or creative cleanup; removal or replacement is explicit and first lists the layers that could then no longer be regenerated. Approved audio never depends on them.

#### 8.8.9 Versioning of profiles, mappings, engines and presets

The chain from a request to a sound has separately versioned links, and the specification keeps them distinct (no schema or persistence mechanism is prescribed):

| Link | Meaning |
|---|---|
| Stable synthesis profile identity | The name of a curated sound intent (for example a dark evolving drone); never reused for a different sound |
| Versioned profile definition | The bounded parameters, ranges and restraint limits of the profile at one version |
| Versioned engine-specific profile mapping | How one engine adapter resolves that definition into engine parameters, at one version |
| Engine version | The exact engine build that rendered the sound |
| Preset version and asset digests | The preset, wavetable and other assets with their versions and content digests |
| Resolved synthesis parameters | The exact values handed to the engine after resolution |
| Musical context and generation seed | The effective context (§8.7) and the random seed |
| Immutable rendered stem | The audio bytes; the only link on which playback depends |

A recipe records the profile definition version and, for each layer it has rendered, the whole chain. **An existing recipe MUST NEVER silently resolve to a materially different sound because a preset, a mapping or an engine was upgraded**: an upgrade adds new versions beside the old ones and a recipe keeps pointing at the versions it was authored with until the operator explicitly moves it. The same applies to sampled instruments: an instrument's catalogue version (§8.5.5) is part of the layer's record.

Where the original dependencies are no longer available, **existing rendered stems remain usable**; the recipe shows which links are missing and what regeneration is therefore limited; regeneration with updated dependencies requires an **explicit new candidate** that the operator can audition and compare with the old one (§8.6.2); and approved and published audio is unaffected (§8.8.5, §8.5.7).

### 8.9 From candidate to available: evaluation, qualification, selection and provisioning

Engines, renderers and libraries pass through four stages with different evidence and authority. Passing one stage never implies the next, and no stage requires a later one in order to begin.

| Stage | What it is | Where and by whom | Evidence | Production effect |
|---|---|---|---|---|
| 1. Candidate investigation | Temporary, isolated evaluation of candidate engines, libraries and integration mechanisms with licence-clean fixtures | Development environment (devcontainer or ignored scratch space), by the developer or agent within the repository rules; never the appliance | Software investigations I18, I20, I23, I25 | None: not a dependency, not committed to Git, nothing installed on the appliance |
| 2. Hardware qualification | Controlled, **temporary** evaluation on the OptiPlex of CPU and memory use, rendering throughput, thermal behaviour, storage footprint, audio quality, worker isolation and impact on existing playback | OptiPlex, **operator-authorised and operator-run**, in a scratch location outside Cue's managed storage, removed afterwards unless the owner decides otherwise | Hardware investigations I19, I24; A61, A81 | None: no production dependency, no service or configuration change, no change to the installed Cue, the recovery set ([RELEASE-AND-RECOVERY](../RELEASE-AND-RECOVERY.md)) or the V1 baseline tag |
| 3. Technology selection | Formal choice of an engine, renderer or format in a technology ADR that cites the investigation and qualification evidence | Owner acceptance of the ADR | The ADR | Selects; installs nothing |
| 4. Production provisioning | Persistent installation of the selected, qualified engine and its assets through the documented offline provisioning and recovery mechanism (§8.5.6, §8.8.8) | The operator, in MANAGEMENT while idle | Provisioning record: version, digest, licence, attribution | The only stage that puts anything on the appliance for production use |

**Terms.** A **candidate** is named for evaluation and is never exposed to the operator. **Qualified** means it passed its listed software and hardware criteria (§8.5.4, §8.8.2) with dated evidence, for that exact version. **Selected** means its technology ADR is Accepted. **Provisioned** means installed through stage 4 and integrity-verified. **Available** means qualified, selected where a technology choice was needed, provisioned and recorded with its licence; only available items are offered as production-ready capabilities. Everything else is listed with its status and reason (unavailable, unqualified, gap) and is never replaced silently by something else.

**Rules.**

1. A candidate is evaluated **before and independently of** selection; it is never provisioned for production in order to be evaluated, so there is no circular prerequisite between evidence and selection.
2. A technology ADR may be proposed on software evidence. Its acceptance needs the hardware qualification evidence it names; that evidence belongs to the technology decision and to qualification, never to unrelated contract work.
3. **Contract and fixture work never waits for any candidate, selection or hardware result**: the instrument catalogue, the synthesis profile registry, the layer model, admission, versioning and every scenario run against fixtures and a fake renderer or engine.
4. Real-engine integration for production starts from the selecting ADR (V8 onward, ROADMAP).
5. Temporary evaluation changes neither the V1 baseline, the installed Cue, the configuration, the audio path nor the recovery set, and plays no audio on the appliance without the operator.
6. A failed candidate remains a candidate or is recorded as a gap, with its fallback; an unqualified or unselected engine or instrument is never exposed as a production-ready capability.

### 8.10 Creative sessions and multi-cue authoring

*Owner-directed refinement of 2026-12-25 (third). A functional and architectural contract, proposed in ADR 0024, 0020, 0023, 0025, 0027 and 0031 (all Proposed). Specification only; it prescribes no persistence schema and no implementation.*

#### 8.10.1 Governing principle: three separate activities

A band rehearses in passages, not in single configured jobs. The operator MUST NOT have to configure a generation job, name a cue, choose instruments or touch the screen between musical passages. Three activities stay separate:

| Activity | What happens | Where |
|---|---|---|
| During the jam | Capture and musical exploration with GO and STOP | CREATIVE, foot controller |
| After the jam | Review, generation, refinement and arrangement | CREATIVE, management device |
| During performance | Deterministic playback of approved material | PERFORMANCE |

Capture-first (§8.2) is the initial implementation; qualified audible generation during capture remains a later extension. **Real-time synthesis and AI are never prerequisites of multi-cue sessions**: a session works with no engine, no instrument library and no AI model installed, because capture and review need none of them.

#### 8.10.2 The Creative Session and its relation to the domain model

A **Creative Session** is a first-class logical concept. It is scoped to a selected song or to a provisional song draft; may contain planned cue slots, captures and takes, generation jobs and candidates; preserves the relationship between captured source material, creative intent and target cues; can be interrupted and resumed; is subject to the storage and retention policy (§11); and is **not** an approved or published performance arrangement.

Existing concepts are extended rather than duplicated:

| Concept | Meaning in this specification | Relation to §5 |
|---|---|---|
| Song | The reusable unit of the library (§5). A *provisional song draft* is a song under construction that exists only as a draft until the operator completes it | Existing; the draft is a state of a song, not a second entity |
| Creative Session | The authoring workspace for one song or provisional draft (this section) | New; owns no audio of its own, only references to it |
| Cue | One operator-triggered musical event (§5) | Existing; a session never creates a playable cue by itself |
| Cue slot | An **authoring target** inside a session: a stable identity with optional name, position and intent | New authoring-only concept; it becomes a cue only by an explicit operator action and is never playable because a capture exists |
| Capture | One finalised, bounded GO–STOP recording of a source (an immutable source asset with timing and channel metadata) | The recorded part of the existing *Take* concept; an interrupted or failed capture is not a capture |
| Take | A capture filed as one of the alternatives of a cue slot or of a provisional passage | Refines the existing *Take*; a slot may have many takes and one capture may serve several slots as source |
| Passage | A capture that is not yet associated with a cue slot, shown with a deterministic temporary label | A role of a capture, not a separate entity |
| Candidate | A generated result (rendered stems of an arrangement revision) | Not a take: *generated* material is a candidate, *recorded* material is a capture |
| Recipe, musical layer, rendered stem | As in §8.6 | Unchanged |
| Arrangement revision | The editable cue and layer relationship (§5) | Unchanged; the session points to revisions, it does not contain published state |
| Published performance build | Immutable prepared playback representation | Unchanged; a session never publishes or activates one (§8.10.11) |

The persistent representation is deliberately undecided. ADR 0017 (Accepted) fixes songs, cues, layers and assets; this section adds the session, the cue slot and the capture and take roles on top of it and changes none of them. Provisional song drafts are created and developed in CREATIVE under the owner's clarification of 2026-12-25 (OD-01, ADR 0034; reconciliation C20 resolved): see §8.10.13.

#### 8.10.3 Planned sessions

An ordered collection of cue slots can be created before rehearsing. Every field beyond the minimum needed to capture safely is optional. A slot may define: stable identity; an optional human-readable name; the intended position in the song's cue sequence; musical role; creative intent; optional instrument and synthesis profile choices; musical-context overrides (§8.7); density, prominence and register; intended playback behaviour; and capture and generation status. Example: 01 Intro (distant piano and eerie spectral textures); 02 Heavy section (oppressive, evolving synth and low strings); 03 Interlude (sparse, mournful trumpet); 04 Outro (slowly dissolving atmospheric texture).

The operator arms the planned session before playing. Then:

1. GO starts capture for the armed slot.
2. STOP safely finalises and retains the capture.
3. In an explicitly selected **sequential capture workflow** the next slot becomes armed, **without starting anything**.
4. The next GO starts capture for that slot; repeat until the sequence is complete.

Automatic arming is permitted only in that explicit workflow and never initiates recording, audition of a candidate or playback. The controller shows the armed slot and the meaning of the next pedal action. At the end of the sequence the session does **not** wrap, does **not** create another cue, indicates that the planned sequence is complete and waits for an explicit operator action: continue, repeat a slot or enter review. An earlier slot can be selected to capture another take without modifying existing takes.

#### 8.10.4 Exploratory sessions

When the structure is unknown, each successful GO–STOP cycle creates a new provisional passage with a deterministic temporary label (Passage 01, Passage 02, Passage 03). A label is a human-readable name, **not** an identity: every passage has a stable identity independent of its label. Capture requires no final song or cue name, no instrument selection, no atmospheric description, no known scale or key and no completed recipe.

After capturing, the operator may rename a passage, create a cue from it, associate it with an existing cue or slot, retain it as an alternative take, order its eventual cue placement, reuse it as source material or discard it through the existing safe asset operations (§11.2). An interrupted or failed capture never creates a misleading successful take. Cue never infers permanent section names (verse, chorus, bridge) without the operator's confirmation.

#### 8.10.5 Takes, repetition and regeneration are different things

A new take never replaces or deletes a previous take silently. The operator can compare source captures, choose a preferred capture for generation, generate alternatives from an existing capture, reuse existing analysis where it still applies, retain alternatives, associate different captures with different layers where supported, and capture another take for an existing cue. Four operations stay distinct: **repeating a capture** (a new recording), **regenerating an arrangement** from existing material, **selectively regenerating one musical layer** (§8.6.3) and **rebuilding the composite mix**. Selective regeneration, layer locking and immutable assets keep their contracts.

#### 8.10.6 Creative intent inheritance

Creative intent is inherited **song, then cue, then layer**, each level optionally overriding the one above. A song may default: musical character, atmospheric character, density, prominence, register, harmonic tension, preferred instruments or sound profiles, spatial character and dynamic behaviour. Example: song default dark, sparse and mournful; intro override fragile, distant and unsettling; heavy section oppressive and slowly evolving; interlude clean, sparse and expressive; outro dissolving and spacious. The deterministic precedence and validation rules of §8.7.3 apply to every field: explicit operator intent outranks inference, and intent is advice to generation, never a hidden edit of audio. **A change to inherited intent never silently modifies existing rendered audio, locked layers or published material**: it surfaces the affected draft dependencies (§8.7.8) and requires an explicit regeneration of the layers the operator selects.

#### 8.10.7 Rendering policies: immediate and deferred

The rendering policy of a session is **explicit and visible**.

- **Immediate** (for work on one cue): after capture finalisation the previously selected offline analysis and render operation may be requested, as in §8.2.
- **Deferred / batch** (for capturing several passages): STOP finalises and retains the capture **without starting any heavyweight analysis or synthesis**, so the operator keeps capturing without waiting for earlier passages. Afterwards generation can be requested for a selected capture, a selected cue, a selected subset of the session or all eligible pending cues. **Deferred is the proposed default for multi-cue sessions.**

A capture that lacks sufficient musical intent or a valid recipe stays **pending operator configuration**; it never produces arbitrary audio.

#### 8.10.8 Session lifecycle, jobs and cancellation

The creative state model (§8.2) is extended to distinguish: session lifecycle (open, suspended, closed); armed capture target; active capture; capture finalisation; pending generation; active analysis or rendering; candidate readiness; audition; review; approval; and cancellation or failure.

- At most **one foreground capture or audition**, and initially at most **one heavyweight analysis or rendering job**. Queues are explicit and bounded; unrestricted concurrent rendering does not exist.
- A queued job does **not** start if it would interfere with an active capture, would violate storage admission, has invalid source dependencies, targets a stale recipe or revision, or the appliance has left CREATIVE. Heavyweight jobs are deferred during an active batch capture session.
- A failed render never deletes the source capture and never blocks review of unrelated successful candidates.
- **STOP is contextual to the foreground operation** (owner decision OD-03, 2026-12-25): see the foreground definition and the STOP table below. It never cancels a background job or the pending queue.
- Cancellation of a job is explicit, specific and made on the management device: see "Explicit job cancellation" below. Closing or suspending a whole session never silently deletes retained source material.
- No operation starts playback when rendering finishes.

**Foreground status.** The creative state model records exactly one *foreground slot*, which is empty or holds one operation: an active **capture**, a qualified **live generation**, an active **audition**, or an **offline generation the operator explicitly selected as the foreground operation**. Every other generation job is **background** (running) or **pending** (queued). An ordinary render started by the immediate or deferred policy is background and does not become foreground merely because it is consuming CPU or rendering audio. Entering the foreground slot is always an explicit operator action. The controller (pedal indicator, management device, status) shows which operation will receive STOP and visibly distinguishes four states: the active foreground operation, background generation, pending generation jobs and cancellation in progress.

| Context | STOP behaviour |
|---|---|
| PERFORMANCE playback | The existing authored termination policy (ADR 0018), unchanged |
| Active capture | Safely finalise the capture |
| Qualified foreground live generation | End generation and finalise the permitted retained result |
| Active audition | Stop the audition |
| Explicitly selected active foreground offline generation | Request bounded cancellation, preserving a consistent draft |
| Background generation jobs only | No effect |
| Pending generation jobs only | No effect |
| Idle | No effect |

If a foreground capture or audition coexists with background work, STOP targets the foreground operation only and the background jobs and the pending queue are unchanged. The isolation, interference and bounded-concurrency rules above and ADR 0025 stay authoritative.

**Explicit job cancellation.** Semantic commands cancel a selected pending job, a selected active background job or a deliberately selected set of pending jobs (where supported). They are management-device creative operations (§10.4), not foot-controller gestures, and no long press, pedal combination or new physical control is introduced. Cancellation preserves committed source captures and unrelated successful candidates, never leaves a partial asset referenced as valid, never starts playback and never approves or publishes anything.

#### 8.10.9 Storage, bounds and recovery

Session material integrates with §11 and ADR 0020: source captures, alternative takes, analysis results, pending job reservations, rendered candidates, retained layer stems and staging data are accounted for, bounded and protected by the existing classes. Configurable limits exist for capture duration, captures per session, total session storage, pending generation jobs, job execution time and retained alternatives; there is no unbounded recording or generation, and defaults are proposals set by measurement (I26, I27).

Interrupted captures and jobs recover safely and never expose incomplete assets as valid. After an unexpected shutdown the appliance returns to silent PERFORMANCE per the boot contract (§4.1), keeps successfully committed draft captures and session state, **does not resume recording or generation**, and lets the operator explicitly continue the session. Disposable captures and abandoned candidates are reclaimed by the bounded retention policy; explicitly retained, protected and referenced material keeps its protection. A full project backup preserves retained editable session material where the archive contract supports it; a performance backup never depends on session data (§11.4).

#### 8.10.10 Foot controller contract

The simple GO and STOP workflow is preserved: no multi-button combination, long press or menu sequence is required.

| Context | GO | STOP |
|---|---|---|
| Planned capture | Start capture for the armed slot | Finish the capture safely; if sequential capture is on, arm the next slot without starting it |
| Exploratory capture | Begin a new provisional passage | Finish the current passage safely |
| Audition | Existing contextual behaviour, with the active operation clearly identified | Stop the audition |
| Foreground live or offline generation (only where explicitly selected as foreground) | Existing contextual behaviour | End or request bounded cancellation of that foreground operation |
| Only background or pending generation, or idle | No effect | No effect |

Every physical action uses fresh button edges, mode and control-epoch validation, the existing held-button and reconnect protection and serialised command admission. A display or transport failure never starts a capture, advances a slot unexpectedly or starts audio. An active capture stays bounded and stoppable from the physical controller. Physical mappings remain provisional until the real foot controller is qualified (P03).

#### 8.10.11 Session completion and performance

Completing a session is distinct from cue approval, song publication and build activation, and **never publishes or activates anything**. The operator explicitly chooses which finished arrangements become cues of the song. The result supports several independent cues per song, silence between cues, finite one-shot, sustained and looping cues, authored intro-loop-release behaviour (§6.4), rehearsal navigation and repetition, and composite cues of USB audio plus generated atmosphere with Bus A and Bus B kept independent. **Capture order is an authoring convenience, not an authority over performance order**: a cue's place in the performance sequence is explicit. Automatic song-position recognition, live harmonic tracking in PERFORMANCE and automatic cross-cue transitions are not part of this refinement. PERFORMANCE consumes approved rendered bytes and deterministic playback instructions only and has no dependency on sessions, capture, generation or any worker.

#### 8.10.12 Optional future extensions (not requirements)

Continuous long-form jam recording with passage markers and later segmentation; qualified audible generation during capture; semi-automatic passage identification; richer multi-input analysis. None delays the planned and exploratory workflows.

#### 8.10.13 Provisional song drafts (owner decision OD-01, 2026-12-25)

A musician can create, name and develop a provisional song draft entirely in CREATIVE and must not need MANAGEMENT merely to begin capturing a newly discovered riff or an unnamed song. ADR 0034 (Accepted) clarifies ADR 0017; the operation modes are in the matrix of §10.4:

| Draft lifecycle step | Mode (summary; the matrix of spec §10.4 is authoritative) |
|---|---|
| Create, name and rename a provisional song draft | CREATIVE or MANAGEMENT |
| Associate captures and takes with a draft | CREATIVE |
| Create and refine draft cues; approve creative arrangements | CREATIVE |
| Publish song revisions | MANAGEMENT, subject to the existing admission rules |
| Manage performance setlists | MANAGEMENT |
| Activate a performance build | The existing explicit activation contract |
| Play approved performance material | PERFORMANCE |

A draft persists across sessions and appliance restarts and stays reviewable and editable in CREATIVE without publication. It is authoring state: it is not part of the published song library used by PERFORMANCE, in no setlist and in no build. Creating, naming, approving or completing a draft never publishes or activates anything. Authoring, creative approval, song publication, setlist management and build activation stay five distinct operations, and publication, operational setlist management and destructive asset operations keep their MANAGEMENT admission. An approved draft is published through the existing explicit MANAGEMENT workflow (§11.3).

### 8.11 Persistent review and independent audition

*Owner-directed refinement of 2026-12-25 (third); proposed in ADR 0024 (extended) and ADR 0023. No implementation.*

#### 8.11.1 Review independent of the session and the band

The operator can return at a later rehearsal or a dedicated listening session and review retained material **independently of the band playing**. Review depends on none of: an active creative session, a connected input source, the original USB import stick, an installed AI model, the original synthesiser or sampler (when rendered audio is retained) or a network.

From the song and cue library on the management device the operator can browse songs, creative sessions, captured passages, draft cues, retained generation candidates, approved cues, published cue arrangements, individual instrument layers, and alternative takes and retained revisions. The status and identity (revision, candidate, state) of the selected version are visible. **Playing existing audio never creates a revision.**

#### 8.11.2 Listening perspectives

Explicit audition is supported of: (1) the original source capture; (2) one rendered instrument or synthesis layer; (3) the complete generated atmosphere with all enabled layers; (4) an imported audio asset in isolation; (5) a complete composite cue, imported and generated audio together with approved routing; (6) retained alternative candidates; (7) approved and published cue arrangements. The operator can hear a generated atmosphere without the source capture and without live input. Temporary audition-only **solo and mute** are supported and never change stored layer enablement, recipes, approved arrangements or published builds.

#### 8.11.3 Controls

Semantic operations: select material; start; stop; restart from the beginning; repeat the selected material; select the previous or next review item while idle. Pause and resume may be investigated if compatible with the playback contract and are not a prerequisite. Retrospective review needs no foot pedal; contextual pedal behaviour (§8.10.10) is preserved where it applies. **Selection and navigation never start audio.**

#### 8.11.4 Direct listening versus authored preview

Two kinds of audition are distinct: **listening directly** to retained rendered audio (needs no engine, sampler or model) and **previewing the authored cue behaviour**: finite playback, delayed layer starts, stereo positioning, loops, sustained layers, authored release and stop, and composite scheduling. An indefinite cue stays explicitly stoppable and within the audition safety bounds. Temporary review settings never modify the performance version of a cue. Authored preview reuses the composite scheduling contract of ADR 0019 and V5 and never a competing implementation; how it is integrated is settled by the owner decision of §8.11.9 (integration checkpoint IC1).

#### 8.11.5 Output and listening safety

Audio plays through the appliance's configured USB audio interface; the management device is only a controller and never an audio output. The authored routing contract is preserved in authored multichannel audition: imported samples on Bus A, generated atmospheres on Bus B. Audition of a raw source capture uses an explicitly selected, safe audition route (§8.11.8), and **live input monitoring is never enabled automatically**. An audition level independent of the published cue gains applies and never changes them; attenuation-only gain, audio safety limits and explicit playback admission still hold (§7.3).

#### 8.11.6 Admission and state

Review and audition are CREATIVE operations under the matrix of §10.4 (a provisional song draft can be reviewed there as well); read-only browsing is available wherever read-only inspection is. Creative audition and performance playback never run concurrently, and audition while PERFORMANCE playback is active is refused. Audition never activates a different build, advances the active setlist, changes the armed performance cue, modifies approved audio, requires regeneration of retained audio, publishes a draft or alters the selected performance profile: **the previous performance selection is intact on return**, which happens only through the existing explicit mode transition (§4.1).

#### 8.11.7 From review to authoring

From review the operator may explicitly retain a candidate, create a draft from approved material, modify draft layers, regenerate selected layers, change a draft's authored playback behaviour and approve a draft. These are separate authoring operations under the existing revision, protection and publication contracts; **listening never approves, publishes or promotes anything**.

#### 8.11.8 Audition routes: authored multichannel and explicit stereo (owner decision OD-04, 2026-12-25)

Review must be possible with a stereo-only interface (for example a dedicated listening session with an Audient iD4 or another qualified stereo-only USB audio interface) and does not require a four-output interface. Two audition routes are distinguished:

1. **Authored multichannel audition** preserves the authored logical Bus A and Bus B routing when an appropriate qualified physical interface and route are available.
2. **Explicit stereo audition** uses a deliberately selected stereo output pair for independent creative listening of source captures, individual layers, complete generated atmospheres, imported assets, retained candidates and approved or published material.

**Stereo composite preview** is an explicitly requested audition-only stereo mix of material otherwise assigned to separate logical buses. The existing bounded gain, peak-safety and attenuation-only constraints apply (§7.3, SP-30). The mix is identifiable as an *audition representation*, not the original multichannel routing, and **never claims to validate** physical Bus A and Bus B separation. Temporary solo, mute and audition-level settings stay distinct from the stored arrangement.

Strict PERFORMANCE boundary: independently routed performance buses are never silently downmixed or collapsed; an unintended output device is never substituted; published layer routing is never modified because an interface has fewer outputs; an audition-only routing override is never persisted into a published cue or an active performance profile; a performance build that requires independent stereo buses is still **rejected** when the physical configuration cannot satisfy the output contract (§7.1); the existing USB-only stereo playback path is unchanged.

State and safety: stereo audition is an explicit CREATIVE operation; the selected route is **validated before audio starts** and an unqualified or invalid route is refused (`AUDITION_ROUTE_UNSAFE`); selecting a route starts no audio; live input monitoring is not enabled automatically; disconnection or invalidation of the audition interface follows the existing fail-safe audio behaviour (stop, release, no substitution); returning to PERFORMANCE restores or validates the existing performance selection and routing independently of any audition setting. Which interfaces are qualified is hardware evidence (A35, I27), not a contract prerequisite.

#### 8.11.9 Authored preview integration checkpoint (owner decision OD-02, 2026-12-25)

Foundational V5 and V7 are developed **independently**. V5 establishes the deterministic scheduling and playback contract (layer timing, delayed starts, loops, sustained playback, intro-loop-release, gain and routing, termination and advancement semantics, simulated authored preview). V7 establishes capture sessions, cue slots and takes, generation and retained candidates, direct listening to rendered audio, individual layer audition and basic composite listening with temporary audition controls. **V7 direct listening does not require the completed V5 scheduler**, and no V5 work depends on V7.

An explicit **integration checkpoint IC1** (ROADMAP, "Integration checkpoints") depends on the relevant V5 scheduling contract and on V7 creative arrangement availability. Once both exist, authored creative cue preview is integrated **using the same scheduling semantics intended for PERFORMANCE**: the operator previews a draft arrangement with its authored layer offsets, finite and indefinite playback, loops, releases, stop behaviour, spatial placement and, where the hardware supports it, composite routing. There is no separate competing implementation of performance scheduling for preview. Preview needs no publication, and never modifies the selected performance build, the armed cue, the setlist position or published assets. IC1 completes before integrated V12 qualification and before the complete authored cue review workflow may be called supported; it is not deferred to V12. Software simulation, physical output integration (V6) and hardware qualification (V12) stay distinct.

### 8.12 Rehearsal learning, timing profiles and musical landmarks (owner direction of 2026-12-27; ADR 0039 and ADR 0040, Accepted)

*A logical contract. No persisted field, file or schema is prescribed, and persistence format 1 is not changed (§11.6).*

#### 8.12.1 Three separate kinds of information

| Kind | Content | Mutability |
|---|---|---|
| **Musical material** | Approved generated audio, arrangements, stems, gain settings and authored playback behaviour (§8.6, §7.6) | Immutable once approved |
| **Learned timing profile** | Versioned evidence and interpretation of how the band typically plays a song or passage | Candidates are working data; approved revisions are immutable |
| **Current live timing state** | Volatile observation and estimation for the current rehearsal or performance (§7.5.3) | Volatile; never persisted by PERFORMANCE |

A timing profile may retain (logical concepts, not fields): song identity; cue or passage identity where relevant; opening pulse and tempo estimate; typical tempo ranges; tempo variation between rehearsals; relevant subdivision interpretations; timing transition observations; confidence; the number and quality of observations; provenance and revision information; known uncertainty and unsupported situations.

#### 8.12.2 Learning rules

- Learn progressively from repeated rehearsal observations, in REHEARSAL only. One anomalous rehearsal never overwrites established knowledge; unreliable input is rejected or down-weighted; uncertain or contradictory observations are treated conservatively.
- Song-level and passage-level timing are separate. No song is required to have a fixed tempo, and a single tempo is never assumed to hold through a song.
- Previous approved profiles are retained. Retained observations are bounded. The band is never recorded continuously solely for timing learning; compact timing evidence is retained instead of raw audio by default.
- Evidence accumulates in bounded volatile memory during a run and is committed only while idle, through shared storage admission (§11.5.5); an interrupted run loses its uncommitted evidence and never leaves partial profile data.
- Repeated rehearsals are expected to produce useful **candidate** profiles with minimal operator intervention. A candidate is never an approved profile.

#### 8.12.3 Songs, cues, passages, landmarks and silence

Songs contain several independent generated cues separated by arbitrary periods in which Cue plays nothing; musical timing cannot depend on one audio file running through the song. Defined contexts:

| Context | Meaning |
|---|---|
| Song-level timing context | The band's typical timing for the song; owns the opening prior of cues that start with the band |
| Cue-level timing context | Timing applicable to one cue; anchors its timing-sensitive layers |
| Passage or section landmark | An **explicit, authored** point (for example "second verse") to which musical position is anchored; no autonomous section recognition is required |

- **Song-level knowledge is optional (document format, V4T T1; [TIMING-DOCUMENTS](../TIMING-DOCUMENTS.md)).** Cue may acquire reliable timing evidence for one rehearsed passage without observing the song, and it never invents song-level timing to complete a document: a retained observation, candidate or approved profile holds at least one passage and the song-level passage `p0` only when song-level knowledge is legitimately supported. Passage-specific knowledge is never read as the song's opening tempo, a passage-only profile is not automatically eligible for any cue or the song opening, and several passages associated with one cue do not choose the passage a playback uses (a later eligibility check fails closed, or uses an explicitly authored and qualified selection strategy). Passage keys are document-local; an observation carries immutable, portable attribution to the exact song structure and cue ordinals it observed, so equal keys never identify one musical passage and a historical observation is never reinterpreted. Candidate and approved provenance keep an aggregate evidence span (counts by clock state, earliest and latest reliable date): it implies no per-passage freshness, so eligibility never silently assumes freshness. None of this is implemented beyond the pure document layer.
- **GO and anchors.** The relationship between GO and an authored anchor is part of the cue contract (opening situations of §7.5.5): the operator triggers the intended cue; Cue never triggers one.
- **Timing between active cues.** Bounded estimation while Cue is silent is permitted only when a timing-sensitive song is explicitly armed and the mode permits it; it uses the same bounded, volatile, suspendable observation (§7.5.9), never an always-on recording system, never autonomous song recognition or automatic cue triggering.
- **Carrying knowledge between cues** is allowed within one armed song while the evidence stays valid under the qualified time bound; it is invalidated when another song is selected, when the reference is lost for longer than the bound, on RESET, and on navigation to an earlier cue or section (a repeat starts from the approved prior and fresh evidence). Stale timing context never starts or shapes a cue of another song.
- **Repetition and navigation in REHEARSAL.** PREVIOUS, NEXT and RESET keep their meaning; repeating a song or a passage starts a new observation and never alters the profile except through the evidence rules above.

#### 8.12.4 Operator control: sufficiency, trial, approval, rollback, reset

The operator can: see whether a song has enough timing evidence; trial a candidate profile during rehearsal (volatile selection for a run); review and approve a candidate; return to an earlier approved revision; reset learned timing through an explicit, appropriate maintenance action (MANAGEMENT, confirmed); and continue to use free-running cues with no timing profile. **Rehearsal observation never alters an approved profile or the timing configuration of an approved performance.** Approval and rollback are explicit commands against a fresh revision (§10.3), admitted in REHEARSAL or CREATIVE **while playback is stopped** (owner decision O4); reset is MANAGEMENT only. Approving a profile never silently modifies an active or previously published performance revision, is not publication and is not activation: a performance that uses the new profile is a **new immutable revision** created through the established publishing workflow (§8.12.5).


#### 8.12.4a Retention, lineage and archival of timing knowledge (owner decisions D-T6-1 and D-T6-2, 2026-12-29; ADR 0046 and ADR 0047, Accepted)

Revision identities are immutable and revision numbers are never reassigned: within a song lineage they increase monotonically and **may have gaps**. The operator may, explicitly and never automatically, remove an individual approved revision that is retired or superseded, is not the current approved revision, is pinned by no retained build and is needed by no pending transaction, when one verified applicable Full backup covers the song as it is now including that revision, after reviewing and separately confirming it in MANAGEMENT mode; no acknowledgement overrides these conditions, shared documents stay while any root references them, and historical supersession is never rewritten. A song is not retained merely because it holds timing knowledge: the same Full backup is the replacement protection for **complete song archival** (back up the complete song, verify it, review the consequences, confirm archival separately, recover from the archive); a successful backup never removes anything by itself, and every other existing protection still applies.

#### 8.12.5 From an approved profile to a performance

An approved profile revision is immutable. A performance build pins the profile revision it uses by identity and digest (as it pins effective gains). **A newly approved profile does not require regeneration of otherwise unchanged creative audio:** publication creates a new immutable performance revision that references the new profile revision and the unchanged assets by identity; because assets are content-addressed the bytes are stored once and nothing is copied (ADR 0036). Activation remains the separate idle selection of §5.2, and a published revision keeps its profile reference for life.

#### 8.12.6 The reference-only rehearsal workflow (first rehearsal and every rehearsal)

A song may have **no learned profile, no eligible timing prior, no reliable beat phase and timing-sensitive generated material**. Learning must not depend on that material playing: the workflow works even when every generated layer is silent.

1. The operator selects the song or prepared arrangement in REHEARSAL (explicitly; §8.12.9 for an unpublished arrangement).
2. The operator **explicitly starts an observation run**. Nothing starts a run implicitly: not entering REHEARSAL, not selecting a song, not audio being present at the interface.
3. The band plays naturally, without a click.
4. Cue observes the configured rhythmic reference (§7.5.4) with bounded, volatile observation.
5. Cue collects bounded timing observations (§8.12.7).
6. Cue may play eligible **free-running** or otherwise safely playable cues in the same run through the normal GO and STOP; a timing-sensitive layer that cannot safely begin is withheld per §7.5.12 and does not stop the run.
7. The operator **stops the run**.
8. Cue evaluates the observations and produces or updates a **candidate** timing profile (or reports that evidence is insufficient).
9. The operator may evaluate that candidate in a later rehearsal run (§8.12.8).
10. The operator may explicitly approve a satisfactory profile (§8.12.4).

*Operator simplicity.* The workflow uses the established control principles: GO and STOP keep their meaning; run start, stop, cancel and complete are semantic commands on the management device or an already admitted button meaning, validated by Cue Core (§10.4); there is **no** new pedal combination, **no** mandatory real-time tablet interaction while playing, **no** manual tempo entry, tap tempo or BPM field, and **no** automatic recording because audio is present. A run ends in exactly one outcome: **completed** (stopped and evaluated), **cancelled** (explicitly discarded) or **aborted** (interrupted by a fault, a mode change or a restart). The display shows the run state plainly (§10.2).

#### 8.12.7 Observation lifecycle

| Question | Contract |
|---|---|
| When does observation begin? | Only after the explicit start of a run, with a selected song or arrangement and a reference input that is present; never at mode entry, never from signal presence alone |
| When does it end? | At the operator's stop (completed), cancel, or an abort |
| What is retained? | **Compact timing observations** (pulse, tempo and phase observations with confidence, freshness and attribution), bounded per run, per song and in total by limits to be set by measurement; **never raw rehearsal audio** as an implicit consequence of timing analysis (a raw capture exists only if the operator explicitly retains one in CREATIVE, §7.2) |
| Insufficient or unreliable observations | Rejected or down-weighted and marked as such; a run with too little reliable evidence yields no candidate and a plain "not enough evidence" result, never an invented one; contradictory evidence is treated conservatively |
| Cancelled run | Everything it gathered is discarded; no candidate, no change to any existing candidate or approved profile |
| Aborted run | Uncommitted evidence is lost; nothing partial is committed; the previous state is intact |
| Repeated runs | Each completed run contributes through the conservative learning rules of §8.12.2 to the **candidate** of the same song; one anomalous run never overwrites established knowledge; the contribution is committed only while idle through shared storage admission (§11.5.5) |
| Attribution | Each observation is attributed to the selected song, cue and, where authored, the explicit passage or landmark (§8.12.3) by the armed position and the operator's GO and navigation, never by autonomous section recognition; observations that cannot be attributed are discarded |
| Bounded resources | Observation is volatile, suspendable and degradable (§7.5.9); storage consumption is bounded and counted in the shared admission; excess is condensed or refused, never grown silently |

#### 8.12.8 Candidate evaluation: four different timing objects

| Object | Nature | May enter PERFORMANCE? |
|---|---|---|
| **Transient timing estimate** of the current run | Volatile, discarded at the end of the run | No (PERFORMANCE has its own volatile estimate, §7.5.3) |
| **Unapproved candidate** profile | Working data; may be **explicitly selected for evaluation in REHEARSAL** for a run | **Never**, and never silently promoted |
| **Approved profile** revision | Immutable; produced only by the operator's explicit approval (§8.12.4) | Only through a performance revision |
| **Approved profile pinned to a published performance revision** | Immutable reference by identity and digest (§8.12.5) | Yes, as part of that published revision |

Selecting a candidate for evaluation **does not bypass** the minimum timing confidence requirements or the adaptive playback safety constraints: a candidate that would not be ready as an approved profile is not ready as a candidate, and a candidate never lowers a bound. The display always says which of the four a run is using.

**A selected, eligible candidate may act as a temporary timing prior in REHEARSAL** (§7.5.5a), so that the opening of a timing-sensitive cue can be evaluated before approval: it supplies a tempo estimate only, never beat phase, for the selected evaluation run only. Ending the evaluation, leaving REHEARSAL or a restart clears the selection. It is forbidden in PERFORMANCE, where only the approved profile pinned to the published revision may serve as a prior.

#### 8.12.9 Temporary rehearsal selection of approved but unpublished material (owner decision O3)

An operator may temporarily select an **approved but unpublished** arrangement revision for rehearsal without publishing or activating it. **An unapproved draft is never rehearsal material.** Lifecycle:

- **Explicit selection and deselection:** a semantic command in REHEARSAL, idle, against a fresh revision (§10.3); release is equally explicit. Nothing selects it implicitly.
- **Validation:** asset integrity checks (digests of every asset), compatibility and preparation checks (outputs, layers, declared timing and reference requirements), refusal with a plain reason when any fails; a failed selection leaves the previous configuration untouched.
- **Retention protection:** a selected revision and its assets are retention roots while selected (ADR 0020, ADR 0036) and housekeeping never removes them.
- **Revision identity:** the selection names the arrangement revision and digest; the display shows it as **temporary rehearsal selection**, distinct from the published performance and its revision.
- **Isolation:** the active and previous published performance revisions, the selected setlist position and the armed cue are unchanged and never modified by the selection.
- **Safe transition back:** release, leaving REHEARSAL or a restart returns to the previously selected performance configuration exactly; the selection never survives a restart and never becomes active in PERFORMANCE.
- **Stale selections and commands:** the mode transition increments the control epoch (ADR 0016); commands issued before it are refused as stale, and a selection whose revision became unavailable is released with a plain reason.

## 9. Local AI intent interpreter

### 9.1 Role

The language model is an **interpreter of creative intent**, not a waveform generator, autonomous composer, player or system administrator. It takes textual input from the smartphone and a bounded description of supported capabilities, then proposes a structured recipe or recipe revision. A deterministic application validates its output; actual synthesis is performed by the sound engine.

Example interaction:

> "Give me distant, clean piano pings that respond occasionally to the guitar, not every note. Add a warm dark synth underneath that evolves more slowly. Keep both out of the way when the band gets loud. The texture should continue until I stop it."

A proposal may be:

- Piano instrument; high register with constrained octave relationship; stable high-confidence notes only; sparse event selection, bounded overlap; long soft ambience.
- Synth instrument; lower harmonic follower, slow attack, evolving filter, restrained level; loopable sustain and prepared release.
- Selected clean DI as source; dynamics inferred during capture, then rendered; no automatic live behavior in performance.
- Two independently editable layer blocks on atmosphere bus; optional synchronized reference USB clip.
- Clarification if a choice cannot be inferred: which guitar/input? should piano follow notes directly or answer in the gaps? which layer repeats?

The UI shows the interpreted plan, assumptions, unavailable capabilities and proposed changes before the operator chooses to generate. Do not claim that a prompt itself created, auditioned or approved sound.

### 9.2 Requirements for AI

| ID | Requirement |
|---|---|
| AI-01 | Local operation, no cloud, telemetry, remote inference or network required |
| AI-02 | Inference outside performance/audio callback; stopped or inactive in PERFORMANCE |
| AI-03 | Structured model output constrained to an explicit versioned recipe schema and installed capability registry |
| AI-04 | Deterministic validation of types, ranges, instruments, maximum layers, resources, routing and supported effects; reject unsupported or unsafe fields |
| AI-05 | Propose a draft/diff, never activate, publish, change system settings, delete assets or directly issue audio/HID commands |
| AI-06 | Ask for specific missing intent when needed; do not invent capabilities or source notes |
| AI-07 | Manual recipe/template editing remains possible if AI is slow, unavailable, or disabled |
| AI-08 | Preserve prompt and recipe revision locally where operator opts to retain it, within bounded storage; no sensitive paths/diagnostics in prompt by default |
| AI-09 | Treat all model output as untrusted data; no generated code, shell commands, arbitrary file paths, plugin loads or arbitrary tool execution |
| AI-11 | Spatial intent (position, width, movement, spatial effects, wet/dry) is translated into the same validated parameters as other recipe fields (§7.4, SP-41). Example intent: "keep the low synth centred, make the upper texture drift slowly between the sides, and add occasional distant piano notes slightly to the left". Requests for unsupported spatial behaviour are reported, not approximated silently. |
| AI-12 | AI-assisted layer editing uses the same validated draft-editing commands as manual editing (§8.6.4); it may propose but never silently alters a locked layer, deletes an asset, approves or publishes, and unsupported change requests are reported, not approximated |
| AI-13 | The interpreter never invents confident source observations, never selects a scale when tonality is ambiguous and never bypasses deterministic validation of supported musical constraints; manual musical interpretation works with no model (§8.7.7) |
| AI-14 | Creative intent becomes validated combinations of synthesis profiles, musical constraints and bounded synthesis parameters; the interpreter is not given and does not require the engine's full parameter space, and unsupported requests are reported, not approximated (§8.8.6) |
| AI-10 | Local inference may assist explaining diagnostic status in CREATIVE/MANAGEMENT; authoritative operational messages in PERFORMANCE are deterministic and never fabricated or AI-dependent |

Use a small quantized text model as a candidate on CPU first. A runtime such as llama.cpp with constrained structured output is an investigation path; schema validation remains an appliance responsibility. Select model after measuring interpretation quality on BRØNN-like prompts, latency, CPU/RAM/disk requirements and licensing. Do not specify a permanent model or depend on the old integrated GPU; GPU acceleration is optional only after a successful compatibility and contention spike. Model/instrument downloads happen at explicit maintenance time, not on stage. Record versions/checksums and allow rollback. Do not ship model weights of uncertain redistribution license.

Desired model behavior: concise, musical, recognize silence/background, respect user instructions, translate emotional descriptions to testable settings, avoid repetitive stock drones, avoid unjustified high confidence. If no supported interpretation is available, ask or offer a supported alternative. Text-only AI is sufficient initially; audio analysis serves as structured facts rather than requiring a large multimodal model.

### 9.3 Recipe structure and revision

Illustrative intent/schema shape, not runnable code or binding parameter naming:

```yaml
schema_version: 1
recipe_id: recipe-017
intent: Fragile distant piano; slow warm harmonic bed; background only.
source:
  type: captured_passage
  asset_id: take-guitar-001
interpretation:
  analysis_id: notes-001
  confidence_policy: skip_uncertain
  key_hint: null
layers:
  - instrument: felt_piano
    behavior: sparse_note_follow
    octave: 1
    density: sparse
    role: background_melodic
    envelope: {attack: soft, release: long}
    effects: [{type: reverb, amount: moderate}]
    stereo: {position: slightly_left, width: narrow, movement: none}   # spatial intent, see §7.4
    gain_db: -12
  - instrument: warm_synth
    behavior: harmonic_sustain
    octave: -1
    role: harmonic_texture
    envelope: {attack: slow, release: long}
    effects: [{type: filter, movement: slow}]
    stereo: {position: center, width: wide, movement: {type: slow_drift, depth: small}}
    gain_db: -15
render:
  seed: 741
  requested_behavior: intro_loop_release
```

Symbolic values are proposal-stage intent. The validated executable recipe must resolve them into exact engine parameters or supported enumerations and bounds; unsupported instrument IDs are rejected. Final published layer behavior is configured separately from recipe and validated against actual audio file/frame bounds. AI can suggest, not silently set, the final performance arrangement.

## 10. Management device controller (formerly "smartphone")

### 10.1 Product intent

The phone is part of the appliance: dedicated purpose, no social apps, notifications or general browsing, no SIM/network requirement, no sleep/lock interruption while in operational use. The intended device is the ASUS ZenPad P01Z (formerly Samsung Galaxy S10; owner decision 2026-12-25). The device is intended to be 2–10 m away next to the pedal. Transport, charging, kiosk provisioning, cable robustness, storage battery behavior and boot are explicit qualification items, not assumed capabilities.

Preferred investigation: USB host/accessory transport (e.g. Android Open Accessory or tested serial alternative) for data and appliance-provided power without IP, Wi-Fi or Bluetooth. The OptiPlex remains USB host with audio interface and HID controller. Verify both data and sufficient charging under sustained screen-on workload, including powered hub/repeater if required at 10 m; do not backfeed host or assume a passive cable or accessory mode guarantees charging. Test the exact phone model/OS/version/variant and cable. Do not require rooting or custom ROM unless evidence justifies it and supportability is understood. Prefer dedicated app/kiosk/device-owner policy where feasible. No promise of unattended power-on from fully depleted/off phone until tested. If that cannot be achieved, documented minimal operator action (power on phone) is an owner decision, not a hidden lifecycle dependency.

Storage for one week and occasional month unpowered: test shutdown/standby behavior, actual battery health, safe charging and recovery after depletion. Screen/battery thermal and charging behavior must be qualified under real rehearsal length. Damaged/swollen battery or unreliable cable disqualifies the device. Performance mode remains usable without phone; lack of display never induces playback. Mount securely within operator reach and strain-relieve floor cables.

### 10.2 Screen modes

| Screen | User needs and constraints |
|---|---|
| Performance | Large current/armed cue title, song context, READY/PLAYING/STOPPING/STANDBY/COMPLETE/error, last played, progress/elapsed when valid, explicit looping state, next cue, sample/atmosphere readiness, controller link, connection freshness. *Accepted, not implemented (ADR 0038): the current mode, ready or not ready with the timing reason, and where relevant timing guidance: **Following band**, **Acquiring timing**, **Reference unavailable**, **Approved fallback active**, storage health. No raw BPM histories, signal metrics or beat-phase graphs are required during performance; detailed diagnostics stay in MANAGEMENT* |
| Idle navigation | Select next/previous/reset or jump to song/cue when permitted; never initiates playback |
| Creative | Choose song/cue/source, input meters, capture/analysis/render state, AI conversation, recipe/layers, audition/stop, edit, approve |
| Arrangement | Assign imported/creative assets, inspect and adjust per-layer stereo position, width, movement, spatial effects and wet/dry (SP-40), offsets, loops/release/gain, buses, cue completion and stop policy; intuitive preview of one GO. *Accepted, not implemented (ADR 0041):* enabled instruments and layers; **layer gain in dB with bounded, intuitive controls**; the recommended and the explicitly selected musical timing behaviour of each layer; a timing and fallback preview; audition-only gain, mute and solo shown as temporary |
| Rehearsal *(accepted, not implemented, ADR 0039)* | Current song; whether a timing profile exists and whether the evidence is **enough**; whether this rehearsal is contributing reliable observations; a candidate profile available for review; approved versus working profile. the run state (idle, running, stopped and evaluating, cancelled, aborted); whether a **temporary rehearsal selection** is active and its revision; which of the four timing objects the run uses (transient estimate, unapproved candidate, approved profile, pinned profile; §8.12.8); a **provisional** anchor shown as provisional, never as tracking. Musical guidance in plain words, not raw BPM histories or beat-phase graphs |
| Timing profile review *(accepted, not implemented, ADR 0040)* | Song or passage identity; confidence and stability; candidate versus approved profile and the meaningful differences; **approve, trial or return to a previous profile**; reset learned timing (confirmed, MANAGEMENT) |
| Storage indicator (every screen and mode) | A compact, persistent, read-only indicator of storage level (NORMAL below 85 % used, LOW from 85 %, CRITICAL from 95 % or when the protected reserve is reached), percentage used, real free space and whether new storage-consuming work can be admitted; UNKNOWN when the information is unavailable or stale; never a modal dialog, never an interruption of audio, never an obstruction of GO, STOP or navigation, never a deletion or archival (§11.5.2) |
| Assets/Storage | Usage by category, protected space, reclaimable bytes (what removal would actually free, §11.4.6), source/candidate identity, references and revisions, audition from CREATIVE, explicit deletion; **Backup and archive** screen (§11.4.7): save setlist to USB, restore, export or archive selected songs, backup freshness |
| Settings | Configured device profile/routing, gain/LUFS, storage limits, creative bounds, controller, diagnostics; stage/validate/apply/revert only while idle with appropriate mode |
| Diagnostics | Deterministic actionable reason (e.g. "Atmosphere outputs not available", "Setlist rejected; previous retained", "Status link lost"); no raw sensitive paths by default |

UI should not show a running countdown for an indefinite loop. Show elapsed, LOOPING/UNTIL STOP and actual pending release. Silence is STANDING BY, not necessarily error. Avoid tiny text and distracting animations in performance. Disable controls whose commands are not admitted in current state; on stale/lost status, replace readiness with explicit UNKNOWN/LINK LOST and disable mutating actions. No assumption that USB connection/status presence proves playback hardware or audio path ready.

### 10.3 Bidirectional protocol and authority

- Preserve existing v1 read-only snapshot and terminal client compatibility. New fields require explicit version compatibility or an additive contract; no breaking existing decoder. A separate versioned command/response transport, initially transport-independent (local implementation + fake USB adapter), carries structured requests and result codes.
- Adapter is not a proxy shell or unrestricted filesystem API. Allowlist semantic commands with typed payloads, size limits, mode admission, session/epoch and request IDs. Enforce on appliance, not just UI.
- Proposed request envelope fields: protocol version, session ID, command ID, expected state/config/manifest revision where relevant, action, typed payload. Response: command ID, accepted/rejected/in-progress, stable error code, current revision/state and safe explanatory detail.
- Appliance validates input length/depth/encoding, finite numeric ranges, unknown command, authorization, revision conflicts, duplicate/out-of-order/replayed requests. Reconnect creates new session, invalidates queued old commands, reads fresh authoritative state. Idempotency for non-idempotent operations; no automatic GO retries, no offline command queue. Confirm delete/publish/config change explicitly with fresh revision.
- Heartbeat, monotonic freshness and stale acceptance ordering retain current v1 guarantees (roughly 4 Hz and 2-second staleness). Remote clock uses receiver's elapsed time, not assumed wall clock synchronization. New instance detection, seq progression, bounded queues and dropped status under backpressure. Transport failure never blocks pedal/audio, lifecycle or storage commit.
- Wired possession is not blanket privilege. Pair/provision allowed controller identity explicitly, restrict command rights per mode, protect device permissions and use least-privilege local IPC. No arbitrary remote administration; no ADB debug bridge required in production.
- Commands from HID and phone share one arbitration boundary; phone may navigate while idle but is not needed for GO/STOP. Any UI playback/test action requires conscious selection and an appropriate mode; no unintended touch triggers in performance.
- Settings updates persist through the appliance config service, not direct YAML writes from phone. Storage UI never directly mounts or deletes arbitrary paths.

### 10.4 Creative interface contracts for the management device (refinement of 2026-12-25)

The management device (ZenPad; ADR 0023 and 0026 are Proposed) exposes **musical concepts, not** internal sampler, MIDI, manifest, filesystem or database details. It is not a DAW and has no full piano-roll editor. The final layout is not prescribed here; the initial application keeps the API 21 and x86 requirements. All commands go through the allow-listed boundary of §10.3, are enforced on the appliance, and are admitted only as the matrix below states.

**Operation admission matrix (authoritative).** This table is the single source for which operation is admitted where; ADR 0023 and ADR 0033 refer to it and the feature scenarios test it. Default deny applies **within the scope of this matrix** (creative, instrument-management and synthesis-asset operations): such an operation that is not listed is not admitted. It does not alter or invalidate operations authorised elsewhere (GO, STOP and navigation, import, export, restore and archival, settings and diagnostics: §4, §10.3, §11.4, ADR 0012, ADR 0016), which keep their own admission rules.

| Operation | Admitted mode and state | Refusal reason (illustrative stable names; ADR 0023 fixes the code registry) |
|---|---|---|
| Select an instrument or synthesis profile for a layer | CREATIVE | `MODE_NOT_ADMITTED`, `INSTRUMENT_UNAVAILABLE`, `CAPABILITY_UNSUPPORTED` |
| Add, remove (from the draft), disable or re-enable draft layers; duplicate, replace the instrument, adjust gain, effects, placement and prominence | CREATIVE | `MODE_NOT_ADMITTED`, `LAYER_LOCKED`, `REVISION_CONFLICT` |
| Lock or unlock draft layers | CREATIVE | `MODE_NOT_ADMITTED`, `REVISION_CONFLICT` |
| Change musical context (song profile, cue, passage or layer constraints, strategy) | CREATIVE | `MODE_NOT_ADMITTED`, `CONTEXT_CONFLICT`, `REVISION_CONFLICT` |
| Generate, regenerate or request an alternative interpretation of a layer | CREATIVE | `MODE_NOT_ADMITTED`, `LAYER_LOCKED`, `JOB_ALREADY_RUNNING`, `STORAGE_ADMISSION_REFUSED` |
| Creative audition (a layer, the arrangement or retained library material; §8.11), including select, start, stop, restart, repeat, previous or next while idle, and temporary solo or mute; compare and restore retained candidates | CREATIVE; refused while PERFORMANCE playback is active | `MODE_NOT_ADMITTED`, `PLAYBACK_ACTIVE`, `AUDITION_ROUTE_UNSAFE` |
| Create or name (rename) a provisional song draft (§8.10.13) | CREATIVE or MANAGEMENT (never publishes or activates) | `MODE_NOT_ADMITTED`, `NAME_CONFLICT` |
| Associate captures and takes with a draft; create and refine draft cues | CREATIVE | `MODE_NOT_ADMITTED`, `REVISION_CONFLICT`, `ASSET_REFERENCED` |
| Publish a song revision (including an approved draft) | MANAGEMENT, subject to the existing admission rules of §4 and §11.3 | `MODE_NOT_ADMITTED`, `NOT_IDLE`, `STORAGE_ADMISSION_REFUSED` |
| Manage performance setlists | MANAGEMENT | `MODE_NOT_ADMITTED`, `NOT_IDLE` |
| Create, arm, suspend, resume or close a creative session; define, name, order or arm cue slots; rename, associate, retain, reorder or discard captures (§8.10) | CREATIVE | `MODE_NOT_ADMITTED`, `SESSION_STATE_INVALID`, `ASSET_REFERENCED`, `CONFIRMATION_REQUIRED` |
| Start or stop a capture (physical GO and STOP or the semantic command) | CREATIVE, with an armed target, within the configured bounds | `MODE_NOT_ADMITTED`, `NOT_ARMED`, `CAPTURE_BOUND_EXCEEDED`, `STORAGE_ADMISSION_REFUSED`, `INPUT_UNAVAILABLE` |
| Request or queue generation (a capture, a cue, a subset or all eligible pending cues), optionally selecting one offline generation as the foreground operation | CREATIVE; never while a capture is active in a batch session | `MODE_NOT_ADMITTED`, `QUEUE_FULL`, `RECIPE_INCOMPLETE`, `SOURCE_INVALID`, `REVISION_STALE`, `STORAGE_ADMISSION_REFUSED` |
| Cancel a selected pending job, a selected active background job or a selected set of pending jobs (management-device command; never a pedal gesture) | CREATIVE | `MODE_NOT_ADMITTED`, `JOB_NOT_FOUND`, `JOB_NOT_CANCELLABLE` |
| Select an audition route (authored multichannel or explicit stereo pair) and request a temporary stereo composite preview; starts no audio | CREATIVE; refused while PERFORMANCE playback is active | `MODE_NOT_ADMITTED`, `PLAYBACK_ACTIVE`, `AUDITION_ROUTE_UNSAFE` |
| Approve a draft or creative arrangement | CREATIVE (as §4); approval is not publication | `MODE_NOT_ADMITTED` |
| Publish and activate a build | As already specified (§4, §11.3); unchanged by this matrix | |
| Provision factory instruments | MANAGEMENT, idle | `MODE_NOT_ADMITTED`, `NOT_IDLE`, `STORAGE_ADMISSION_REFUSED` |
| Provision synthesis engines, presets and wavetables | MANAGEMENT, idle | `MODE_NOT_ADMITTED`, `NOT_IDLE`, `STORAGE_ADMISSION_REFUSED` |
| Remove or replace installed instruments | MANAGEMENT, idle, with consequences shown first | `MODE_NOT_ADMITTED`, `NOT_IDLE`, `CONFIRMATION_REQUIRED` |
| Remove or replace installed synthesis engines, presets and wavetables | MANAGEMENT, idle, with consequences shown first | `MODE_NOT_ADMITTED`, `NOT_IDLE`, `CONFIRMATION_REQUIRED` |
| Permanently delete a retained stem or asset | MANAGEMENT, idle, explicit confirmation (§11.2) | `MODE_NOT_ADMITTED`, `NOT_IDLE`, `ASSET_REFERENCED`, `CONFIRMATION_REQUIRED` |
| Archive or remove reviewed material from local storage (the reclamation of §11.5.3) | MANAGEMENT, idle, of an exact reviewed selection, revalidated and confirmed against a fresh revision; unbacked created or approved material needs a second, distinct confirmation issued by the appliance (§11.5.4) | `MODE_NOT_ADMITTED`, `NOT_IDLE`, `ASSET_REFERENCED`, `REVIEW_STALE`, `SELECTION_INVALID`, `BACKUP_ACKNOWLEDGEMENT_REQUIRED`, `REVISION_CONFLICT`, `CONFIRMATION_REQUIRED` |
| Read-only inspection of catalogue, registry, layers, context, sessions, passages, the song and cue library and storage | Bounded and non-mutating, admitted wherever read-only inspection is already admitted (§4, PERFORMANCE included); uses no creative worker | none; inspection **authorises no mutation** |
| Playback of approved cues (GO, STOP, navigation) | PERFORMANCE (existing contract); *accepted, not implemented (ADR 0039): also REHEARSAL, for approved or explicitly selected rehearsal material, on the same engine* | existing refusals |
| Enter or leave REHEARSAL *(accepted, not implemented, ADR 0039)* | Idle only, explicit, like every mode change (§4.1); creative jobs cancelled and joined when entering | `MODE_NOT_ADMITTED`, `NOT_IDLE`, `QUIESCENCE_FAILED` |
| Select the rhythmic reference input and check its signal presence and level *(accepted, not implemented, ADR 0038)* | REHEARSAL, MANAGEMENT (selection, idle); presence and level inspection also CREATIVE; starts no audio; never passes the input to an output | `MODE_NOT_ADMITTED`, `NOT_IDLE`, `INPUT_UNAVAILABLE`, `REFERENCE_ROUTE_UNSAFE` |
| Observe timing and adapt approved timing-sensitive layers *(accepted, not implemented, ADR 0038; not a command)* | PERFORMANCE and REHEARSAL, bounded and volatile; GO of a timing-dependent cue is refused when its timing prerequisites are not met | `TIMING_NOT_READY`, `TIMING_REFERENCE_UNAVAILABLE`, `TIMING_PRIOR_MISSING`, `TIMING_CAPABILITY_UNQUALIFIED` |
| Commit accumulated timing evidence, produce or select a candidate timing profile for a trial *(accepted, not implemented, ADR 0040)* | REHEARSAL, idle; shared storage admission; never during PLAYING | `MODE_NOT_ADMITTED`, `NOT_IDLE`, `STORAGE_ADMISSION_REFUSED`, `EVIDENCE_INSUFFICIENT` |
| Approve a candidate timing profile or return to an earlier approved profile revision *(accepted, not implemented, ADR 0040; placement is owner decision O4)* | REHEARSAL or CREATIVE, idle (playback stopped), against a fresh revision; approval is neither publication nor activation and never modifies a published performance revision | `MODE_NOT_ADMITTED`, `NOT_IDLE`, `REVISION_CONFLICT`, `CONFIRMATION_REQUIRED` |
| Start, stop or cancel a rehearsal observation run *(accepted, not implemented, ADR 0039)* | REHEARSAL; start needs a selected song and a present reference input; a run is never started implicitly and never by signal presence; cancel discards its evidence | `MODE_NOT_ADMITTED`, `NOT_IDLE`, `INPUT_UNAVAILABLE`, `RUN_ACTIVE` |
| Select a candidate timing profile for evaluation in a rehearsal run *(accepted, not implemented, ADR 0040)* | REHEARSAL, idle; volatile; never admitted in PERFORMANCE; does not bypass minimum timing confidence | `MODE_NOT_ADMITTED`, `NOT_IDLE`, `EVIDENCE_INSUFFICIENT` |
| Select or release a temporary rehearsal arrangement *(accepted, not implemented, ADR 0039)* | REHEARSAL, idle, against a fresh revision; an approved unpublished revision only, never a draft; validated, isolated, volatile | `MODE_NOT_ADMITTED`, `NOT_IDLE`, `REVISION_CONFLICT`, `ARRANGEMENT_NOT_APPROVED`, `ASSET_INTEGRITY_FAILED`, `SELECTION_INVALID` |
| Reset learned timing for a song or passage *(accepted, not implemented, ADR 0040)* | MANAGEMENT, idle, explicit confirmation showing what approved revisions stay referenced | `MODE_NOT_ADMITTED`, `NOT_IDLE`, `ASSET_REFERENCED`, `CONFIRMATION_REQUIRED` |
| Set or override the timing behaviour and approved degradation strategy of a draft layer; adjust authored layer gain *(accepted, not implemented, ADR 0041; gain is already a creative layer adjustment above)* | CREATIVE; refused in PERFORMANCE and REHEARSAL, and refused on a published or active arrangement (it becomes a draft) | `MODE_NOT_ADMITTED`, `LAYER_LOCKED`, `REVISION_CONFLICT`, `GAIN_OUT_OF_BOUNDS`, `FALLBACK_REQUIRED` |

Every mutating operation MUST be: explicitly allow-listed; validated by the appliance against its type, range, identities and capabilities; subject to the mode, state and revision checks of ADR 0016 and ADR 0023; refused with a stable reason code where inadmissible; and independent of the controller transport. The ZenPad is a semantic controller and management interface, not an authority: terminal, keyboard and ZenPad reach the same appliance-side validation, and no controller or UI path may bypass it. Hiding or disabling a control on the device is a convenience and never the enforcement.

- **Rehearsal and timing (accepted, not implemented, ADR 0038, 0039, 0040):** the management device presents musical status, not signal-processing internals: whether Cue is following the band, acquiring timing, has lost its reference or runs an approved fallback; whether a song has enough evidence; and the review, trial, approve and return-to-previous workflow. It never requires manual BPM entry or tap tempo, and adds no pedal gesture. All of it is semantic, validated and authoritative on Cue Core; **no controller wire operation is introduced by this specification.** The operation names above are illustrative reason codes and class names, fixed later by the ADR 0023 registry when an implementing milestone owns them.
- **Layer gain and timing behaviour (accepted, not implemented, ADR 0041):** per-layer gain with bounded dB controls, audition-only gain, mute and solo labelled as temporary, and the recommended versus selected timing behaviour with a fallback preview, in the arrangement editor. Hiding a control on the device is never the enforcement.
- **Instrument arrangement:** list instruments by family and musical character; show availability and qualification status; show the draft's layers; enable and disable layers with simple checkbox-style controls; lock and unlock layer performances; add or replace an instrument; adjust per-layer prominence; audition single layers; request selective regeneration; compare and restore retained candidates.
- **Musical context:** inspect detected source notes and their uncertainty; inspect or override a suggested tonal centre; select a harmonic strategy; optionally choose a root and a scale or custom pitch collection; express intended harmonic tension; inspect the song-level context and cue-specific overrides; enter creative intent in ordinary language where AI is available.
- **Synthesis:** choose a synthesis profile by category and musical character, show its availability and qualification status, and adjust only its bounded musical controls (for example darkness, movement, density, tension, width), never the engine's parameter space.
- **Session preparation:** select or create a provisional song; choose a planned or an exploratory session; choose immediate or deferred generation; define optional cue slots and creative intentions; select and verify input routing; arm the session.
- **Capture view:** shown prominently: the song or session name, the armed cue or passage, the capture state, the input signal status, the capture duration, the number of completed captures, the next planned cue, the current pedal functions, storage or admission warnings and the pending generation count. Normal progression between passages needs no touchscreen interaction.
- **Session review and library:** browse songs, sessions, passages, draft cues, candidates, approved and published cues, layers and takes (§8.11); review captured passages and their source analysis and uncertainty; audition captures and candidates; rename and reorder authoring targets; associate passages with cues; compare and select takes; define or refine atmospheric intent; configure instruments and synthesis profiles; generate selected pending cues; edit layers and selectively regenerate; determine cue playback and termination behaviour; approve completed arrangements. Audition uses the CREATIVE admission and output-safety contracts and never enables raw input monitoring automatically. API 21 and x86 compatibility are retained and no final layout is prescribed.
- **Storage and instruments:** show installed instrument library and synthesis asset storage; show unavailable or unqualified instruments; distinguish factory instruments from creative material; present the consequences of explicit instrument removal or replacement before it is confirmed.

## 11. Storage and asset lifecycle

### 11.1 Requirements

128 GB SSD is a hardware constraint, not an assumption of 128 GiB usable capacity. Maintain actual free-space measurement of relevant filesystem, and one shared admission/retention policy across USB cache, captures, analysis, drafts, rendered assets, published arrangements, AI models, instruments, logs, export scratch and transactional staging. Never solve space pressure by routinely asking operator to manually clean disk.

Proposed starting budgets (validate physical available capacity and model requirements before approval; all GiB):

| Category | Proposed hard limit | Policy |
|---|---:|---|
| USB cache | 20 total, 8 per set (existing discussed constraints) | Active and previous, transaction staging included in admission |
| Creative working set | 8 | Capture, analysis, drafts, temp render; bounded; only explicitly disposable candidates and abandoned working material are cleaned automatically (§11.5.1) |
| Durable/pinned creative and published audio | 12 | No auto-deletion of required active/previous published or explicitly pinned assets |
| Factory instruments (§8.5) | Target 5–8; initial configurable ceiling 10 | Persistent managed assets; explicit provisioning, replacement and removal; no background download; never evicted by cache or creative cleanup |
| Synthesis engines, presets and wavetables (§8.8.8) | Approximately 1 initial; configurable ceiling | Persistent managed assets; explicit provisioning, replacement and removal; no runtime download; never evicted by cache or creative cleanup |
| AI models | Separately configurable (starting proposal 8, to be set after I16) | Explicit provisioning and replacement; no background download |
| Logs/other temporary | Bounded by configured system and application limits | Rotated journal/logs, limited crash/temp/export files; export staging is bounded and counted (§11.4.4) |
| Minimum free reserve | 15 | Global hard floor for Cue-managed writes; must cover OS and non-Cue growth margin |

**Reconciliation (2026-12-25).** The former single "Models and instruments" allowance of 8 GiB is superseded by three separate categories: sampled instruments, synthesis assets and AI models (the three rows above). Summed ceilings: 20 (USB cache) + 8 (creative working) + 12 (durable) + 10 (instruments) + 1 (synthesis assets) + 8 (models) = 59 GiB, plus the 15 GiB reserve = 74 GiB, against about 119 GiB for a 128 GB (decimal) SSD before the operating system, logs and export staging. The ceilings are not simultaneously reached, the global reserve and minimum free-space protections remain authoritative, and the real free capacity of the OptiPlex and the growth of every category must be verified (I15, ADR 0020) before these values are approved. Instrument admission counts archives, extraction overhead, temporary downloads, rendering scratch and concurrent reservations; independently retained stems count within the creative and durable categories and shared bytes are counted once.

The category budgets are ceilings, not allocations or a promise that all can simultaneously be filled. Deduplicate physical bytes by reference/content where practical; never count shared bytes both as free and protected or miscount actual copies. A new job requires category space **and** global space including staging/write amplification and bytes reserved by concurrent jobs. The global reserve takes precedence. If free space cannot be guaranteed (another process writes, disk error), abort/finalize safely, do not corrupt committed state. Performance audio reads should continue, and STOP commands still accepted.

Data sizes: 48 kHz, 24-bit stereo uncompressed PCM ≈ 1.04 decimal GB/hour (0.97 GiB/hour), before overhead; mono capture roughly half. Multiple input streams and candidate renders add linearly. Cap number of inputs, channels, duration, candidate count and actual bytes. Initial proposed max 10 min per take (enough for a musical passage; configurable with absolute approved upper bound); 3 recent disposable render candidates per recipe; 14 days retention for explicitly disposable candidates and abandoned working material only (or earlier if pressure); retained takes, drafts and songs are operator material and never expire by age (§11.5.1). Expiration uses conservative timestamps; incorrect RTC must not delete protected material. These values are starting points, not current implementation.

### 11.2 Lifecycle and protection

- **Temporary:** partial/staged files, cancel/crash remnants. Remove automatically after safe recovery; never activate until complete.
- **Working draft:** disposable unapproved take/analysis/render, **only when explicitly marked disposable**. Retain while current job/revision references it; evict eligible disposable candidates under budget/TTL with clear status. A retained take or a draft the operator keeps is not disposable and is never evicted by age or pressure (§11.5.1).
- **Retained source:** explicitly pin/retain captures needed for future reinterpretation. Source deletion may make future re-render impossible but must not break an approved render; confirm consequence. Protected against automatic cleanup when pinned.
- **Approved asset:** candidate musically accepted; protected unless explicitly unapproved/deleted as permitted. Approval does not itself change active set.
- **Published build:** immutable content closure. Active and previous valid published builds must retain every required dependency, including imported audio; referenced or playing bytes cannot be deleted.
- **Factory instrument and synthesis asset:** installed library assets (§8.5) and synthesiser engines, presets and wavetables (§8.8.8). Not disposable and not part of any published build: never removed by cache eviction, creative cleanup or archival; removed or replaced only by explicit MANAGEMENT action after the consequences (drafts and recipes that could no longer be edited or regenerated) are shown. Approved and published audio stays playable without them.
- **Retained layer stem:** an independent stem of a musical layer (§8.6) takes the protection of the strongest class referencing it (draft, approved, pinned, published); a disabled layer's stem is retained with its draft, shared bytes are stored once, and unreferenced candidates are disposable under bounded retention.
- **Exported:** material covered by a verified export receipt (§11.4.5). Export is evidence, not a retention class: an exported asset keeps every protection it already had (active, previous published, pinned, approved) and is never deleted merely because it was exported.
- **Archived:** old unreferenced versions may be reclaimed under an explicit retention policy if not pinned/protected; do not implicitly delete any approved material under pressure. Owner decides archive/unapprove/delete/export. Archival is an explicit operator action (§11.4.6) that removes local bytes only for material that is unreferenced by any protected revision, not required by a pending transaction and, where the policy requires it, covered by a verified export. Keep metadata small and bounded; avoid infinite revision/tombstone growth.

Retention classes, strongest protection first (a bytes object takes the strongest class that applies and is reclaimable only when no class above *disposable* applies): **active** (playing, selected, in a pending transaction, or an export's active asset closure) → **protected by published revisions** (active and previous) → **approved or pinned** → **exported with verified backup evidence** → **archived-eligible** (explicitly selectable for local removal) → **disposable** (automatic cleanup).

Eviction order: abandoned staging and eligible temp → oldest eligible unpinned disposable analysis/candidates → obsolete unreferenced cache/archives according to explicit retention. Never evict active, pending transaction, playing asset, approved/pinned, current/previous published build or protected source. If no safe candidates remain, refuse new import/capture/render/publish and display required/reclaimable space. Keep current performance intact. Eviction happens at safe points outside audio hot path; transactional import compatibility remains.

### 11.3 Publication and transactional integrity

- Draft revision is mutable through controlled commands. Approval binds exact candidate bytes and settings. Publication creates immutable manifest with resolved file identities/digests, builds and validates full dependency closure, precomputes playback formats/loop points/timing/effective gains, validates device-capability requirements and estimates per-bus headroom.
- Stage all writes within budget, verify lengths/checksums and decode validity, persist referenced bytes and metadata before atomically switching active manifest pointer. Crash during publication: recover old valid revision or fully committed new revision; never partially active content. Keep previous revision and demonstrate rollback.
- Activation is idle-only and explicit for prepared shows; does not start audio. Generation/approval/publish never auto-activate. Existing USB-only verified auto-activation remains separate.
- Build is portable across **qualified** devices by logical bus requirements and format, not hard-coded ALSA card numbers; resolve physical mapping before GO. Distinguish content validation from device qualification.
- Avoid destructive cleanup of existing cache when introducing asset DB. Migration must be idempotent and rollback compatible or have tested backup/restore. Select storage technology after examining repo; prefer minimal dependency and reliable local transaction mechanism over distributable database.
- Track source digest, recipe/instrument/engine/model versions, timestamps if available, approval and publication metadata; retain only necessary prompts and diagnostic data.

### 11.4 Setlist export, archival, restoration and storage UI

The appliance has about 128 GB of SSD. Over time the band will create, approve, publish and retain generated audio, imported samples, source recordings and arrangements. That material must be preservable outside the appliance, local space must be reclaimable deliberately, and a song or setlist must be restorable without being recreated. This section is the single definition of that capability; earlier generic "export" and "backup" wording elsewhere refers to it. It is a V2 specification only: **nothing here is implemented, and the ADR stays Proposed until the owner accepts it** (V2 development as such was authorised on 2026-12-25, which does not accept this decision), and mechanism choices are deliberately open (ADR 0031, Proposed).

Scope boundaries:

- The operator interface is the dedicated management display (§10); the display issues semantic commands and the appliance owns storage, validation, transactions and persistent state (§10.3). The V1 wired status display (ADR 0030) is read-only and is not a management surface.
- Everything works offline: no network, keyboard, console or manual filesystem operation.
- Every operation runs in MANAGEMENT while idle (§4.1). None may interrupt or follow a performance, start audio, or arm, advance or change a cue.

#### 11.4.1 Operator capabilities

| Capability | Meaning |
|---|---|
| **Save setlist to USB** (principal action) | Export the selected setlist at its published revision to a selected backup device, using the chosen profile |
| Restore setlist from USB | Validate an archive and bring its setlist and songs into the library; activation stays a separate explicit action |
| Export selected songs | Write chosen songs, independent of any setlist, to a backup device |
| Restore selected songs | Bring chosen songs from an archive into the library, usable in any setlist, without restoring unrelated songs |
| Archive local songs or setlists | Explicitly remove local bytes of material that is verified safe to remove (§11.4.6); distinct from export |
| Inspect export and backup status | Per setlist and song: freshness (§11.4.5), last verified export, profile, result |
| Inspect reclaimable storage | The bytes that removal would actually free, with the reasons the rest cannot be freed |

Saving a setlist to USB never deletes anything locally. Destructive operations (archive, remove) are separate actions on a separate screen area with their own confirmation and consequence summary; they are never a toggle on, or a follow-up default of, an export.

#### 11.4.2 What an export is and the two profiles

An export is a **portable representation of an authored performance**, not a recording of the live output. It preserves what is needed to reproduce the selected published revision, where applicable:

- setlist identity and revision; song identities and order; logical cue identities and order;
- original imported audio assets (never modified; the digest of each is preserved) and approved generated and rendered audio assets;
- the independent Bus A (sample) and Bus B (atmosphere) stereo buses and the logical output capabilities the cue requires;
- layer offsets and synchronisation, loop regions and crossfades, intro/sustain/outro behaviour, cue completion and STOP behaviour;
- effective gains and normalisation decisions (ADR 0022 pinned gains), and authored stereo placement and movement (§7.4) as the approved rendered assets plus their parameters; *accepted, not implemented (ADR 0040, 0041): effective authored layer gains, per-layer timing behaviour and approved fallback, the approved timing profile revisions the performance uses and its rhythmic reference capability requirement (§11.6)*;
- relevant creative recipes and provenance (Full profile), required audio formats and an archive format version, and integrity checksums.

Indefinite layers (sustains, loops) are preserved as the **finite approved asset plus deterministic playback instructions**, never rendered into an arbitrarily long recording. Exported performance material must be playable on a compatible, qualified appliance without the original stick, the original appliance, an AI model, a synthesis or rendering engine, an internet connection or the original instrument input. Playback on another appliance remains subject to compatible and qualified audio hardware; the device-capability requirements are exported so a mismatch is refused rather than approximated (§7.1). External effects downstream of Cue's physical outputs are outside the export boundary unless a separately approved future capability captures them.

| Profile | Preserves | Omits |
|---|---|---|
| **Full project backup** (recommended default for long-term archival) | Everything in the Performance backup, plus editable arrangement information, creative recipes, approved and retained source recordings, analysis and metadata needed to continue creative editing, and version and provenance information | Disposable render candidates, temporary files and abandoned drafts, unless the operator explicitly selects them |
| **Performance backup** | All required approved audio, song and cue structure, logical output routing, effective playback parameters, looping, timing and stop behaviour, and anything else needed to reproduce the prepared performance | Source recordings and creative working data that playback does not need |

Both profiles support deterministic restoration and playback of the exported published revision. The display must say plainly, in operator terms, the difference between *preserving playable content* and *preserving the ability to recreate or continue creative work*, and must show the estimated size of each profile before the operator chooses. It must not expose archive formats, content-addressed storage, internal manifests or database relationships.

#### 11.4.3 Media and archive compatibility

- **Import sticks are unchanged.** Root-level supported audio files, filename ordering and numeric prefixes (ADR 0002), read-only to Cue, no manifest, no display interaction, never written, never an export target, never written back to automatically. A stick that carries an archive is still a read-only stick; whether and how archives on a stick are offered to Restore is the operator's explicit action, never an automatic import (A55).
- **Backup media** are explicitly selected, writable USB storage. Cue writes to one only after an explicit operator confirmation that names the device (label, capacity, removable-media identity) and the action. A backup device never triggers import, activation, or any change of the active setlist when inserted, restored from or removed (A55). The appliance must refuse a device it cannot positively identify as removable and writable, and must never offer the device holding the active setlist's import source as an implicit target.
- **Archive.** A versioned, portable, self-describing Cue archive, preferably manageable as ordinary files on Windows, macOS and Linux. An illustrative name is `BRONN_Winter_2026_v004.cuebackup`; the extension, container and internal layout are **not decisions**. The eventual format must account for: large audio assets; filesystem file-size limits of common backup media (for example FAT32's 4 GiB); format-version compatibility in both directions; integrity validation (per-asset and whole-archive); interrupted writes; portable restoration; and efficient export without unnecessary duplication (identical bytes stored once). No archive library or serialization technology is selected here; that follows investigation I17 and ADR 0031.

#### 11.4.4 Transactional export

Export is a bounded, recoverable storage transaction.

*Before starting*, the appliance: identifies the setlist or song revision (always a published, immutable revision, never a draft); resolves the **complete required asset closure** for the chosen profile; confirms the selected writable device; calculates required target space including format overhead; checks the appliance's own storage and resource limits (§11.1) including that the minimum free-space reserve is not violated; and obtains operator confirmation showing setlist and revision, song and cue counts, profile, estimated size and target capacity. Insufficient target or local capacity refuses the export before anything is written, stating required and available bytes (A45, A54).

*During export*: source material is only read; referenced assets are protected from cleanup for the life of the transaction and counted as a reservation in admission; the appliance does **not** build a large temporary copy of the archive on the local SSD (it streams or chunk-stages within a small bounded scratch allowance counted against the shared policy); progress and cancellation state are reported; writes go to a staged or visibly incomplete archive representation that no restore or backup listing treats as valid; media removal, write errors, disk exhaustion, power loss, mode-change requests and cancellation are handled so that local content, published builds and previous valid receipts are untouched and the partial archive remains marked incomplete (A46). Boot and recovery never resume, start audio or silently continue an interrupted export.

*After export*: the written archive is **read back and verified** (structure, per-asset checksums, required dependencies present) before the transaction completes. Only then does the appliance record an export receipt (§11.4.5) and report success. The operator sees a clear success or failure status and a safe-removal indication. An incomplete, interrupted or corrupt export is never presented as a valid backup.

#### 11.4.5 Backup freshness and evidence

Backup evidence belongs to the **immutable revision and asset closure that was actually exported**. Per setlist and per song the appliance can tell:

| State | Meaning |
|---|---|
| Never exported | No verified receipt for any revision |
| Exported and verified | A verified receipt exists for this exact revision and closure |
| Modified since last verified export | The current revision differs from the last verified one; a later edit or republish never inherits an older revision's status |
| Export interrupted or failed | The last attempt did not verify; any earlier verified receipt remains |
| Archived (locally removed) | Local bytes were removed while a verified export of that revision existed; restorable from the archive |
| Removed without backup | Local bytes were removed after the operator accepted the double confirmation of §11.4.6 with no verified export of that revision; not restorable unless an older archive holds it |
| Restored from archive | The revision exists locally because of a restore, with its source receipt |

The display can summarise, for example, "2 songs have changes that are not included in the last verified backup." A receipt is evidence that an archive was written and verified **at that time**; it is not proof that the external USB copy is still present or undamaged, and the display must not word it as such. There is no alerting framework: freshness is information shown on the backup screen and in status, never a prompt that interrupts the operator and never a condition that blocks performance. Receipts are small and bounded in number (§11.2).

#### 11.4.6 Retention, archival and reclaimable storage

The retention classes are defined in §11.2. Rules specific to export and archival:

- Saving to USB never deletes local content. A verified export does **not** weaken any protection of active, previous published, pinned, approved or pending-transaction material, and nothing valuable is deleted automatically because it was exported. Routine disposable-content cleanup stays automatic and unchanged.
- The operator may explicitly **archive** (or remove) an obsolete song or setlist locally after the appliance has verified that: it is not referenced by an active or previous published revision or any setlist that must keep it (ADR 0017: remove it from setlists first, as a separate deliberate step); it is not pinned or required by a pending transaction; the consequences are understood (removing retained sources can make future re-rendering impossible, though never an already approved render; the display states this); and, **when no verified export of the song's current revision exists, the operator has passed a doubled confirmation** (below). A verified export is *not* a precondition: the operator owns the decision to discard (owner decision 2026-12-20).
- **Doubled confirmation without a backup.** For a song with created or approved content (including a retained source) that has no verified export receipt for its current revision, archive and delete require two separate, deliberate commands: first the consequence summary of the previous bullet, then a distinct warning stating that no verified backup of this version exists and that the removal cannot be undone ("Are you sure? You have not created a backup."). Neither confirmation is a default, a pre-selected button or a repeat of the first; the appliance validates both against a fresh revision and rejects the removal if the revision changed in between. The display offers **Save setlist to USB** from the warning. Imported-only songs, whose original files remain on the import stick, need only the single confirmation. The doubled confirmation never overrides protection: active, previous published, pinned and pending-transaction material is refused regardless (A48).
- **Input recordings.** Raw input captures (for example a clean guitar DI) are working material that the band also holds in its DAW. They need not be retained: Cue never requires them, an approved render never depends on them, and removing them is allowed under the same confirmations. Approved renders and published assets are always protected and always exported. Full project backup includes only the sources the operator chose to retain.
- Shared assets are physically reclaimed **only when no remaining protected reference needs them**. The display shows the **actual reclaimable bytes** (what would be freed now), never assuming that removing a song frees everything it uses, and lists what keeps the rest.
- No deletion, archival or restore may run while a cue is active or in PERFORMANCE (A52).

#### 11.4.7 Display and operator interaction

The backup and storage area shows: selected setlist and revision; song and cue counts; local storage usage by category (§11.1); estimated export size per profile; the selected USB target and its capacity; the profile choice with its plain-language explanation; export progress and result; backup freshness (§11.4.5); reclaimable storage; and explicit archive and restore controls. Primary action: **Save setlist to USB**. Supporting actions: Restore from USB, Export selected songs, Archive selected songs. Controls whose commands are not admitted in the current state are disabled with the reason; on stale or lost status the display shows UNKNOWN and disables mutating actions (§10.2). Destructive actions are visually and procedurally distinct from save and export, show references and consequences, and use fresh-revision confirmation (§10.3). Operator-facing wording avoids archive formats, internal manifests and storage internals.

General storage display is unchanged from the earlier contract: category usage, reserved and free bytes, protected and reclaimable portions; when space is low, why deletion is blocked and what can safely be reclaimed; confirmation of destructive actions with references and consequences; batch removal of eligible drafts; no delete control for active or published-required objects. The display is optional: automatic retention and admission operate without it, and routine cleanup stays automatic.

#### 11.4.8 Restoration

Restore supports whole-setlist and single-song restoration. It remains silent throughout. The appliance must:

1. Identify and validate the selected archive, and verify archive-schema compatibility; reject malformed, incomplete or unsupported (older than the supported window or newer than the appliance understands) archives (A47, A51).
2. Verify asset integrity and that every required dependency is present; never substitute missing audio and never regenerate approved assets.
3. Prevent path traversal and arbitrary file writes; parse the archive as untrusted input with bounded sizes (§12).
4. Enforce the storage budgets and free-space reserve (§11.1) and protect existing published revisions; stage the import transactionally and commit only when complete.
5. Handle duplicate content efficiently: bytes already present by digest are referenced, not duplicated.
6. Resolve identity and revision conflicts **explicitly with the operator**; never overwrite a newer local revision, never replace an existing published revision, never change the active selection (A53).
7. Preserve original cue order and playback semantics (A41, A53). A restored song is reusable in a different setlist without restoring unrelated songs (A44).
8. Leave activation to the operator: restore adds to the library; a prepared show goes live only by the explicit idle activation of §5.3 and ADR 0020.

A Performance backup restores to a playable revision on a compatible appliance with no AI or rendering component (A42); a Full project backup also restores recipes, retained sources and editable arrangements so creative work can continue as a new revision (A43).

### 11.5 V4 storage management, display indicator and post-backup review (owner decisions of 2026-12-26)

Requirements for ADR 0020 and ADR 0031, accepted as contracts by the owner on 2026-12-26 (acceptance is not acceptance of a persistence technology, a serialization or archive format, a runtime dependency, a migration mechanism, hardware qualification or deployment). The implementation contract is [STORAGE](../STORAGE.md); the first increment (V4.1) implements accounting, health and the logical contracts only. Persistence, publication, export, restore and archival are V4.2 and V4.3. Nothing here is hardware evidence.

#### 11.5.1 Technical housekeeping versus musical retention

- The appliance automatically manages: abandoned transaction staging, incomplete writes, temporary files, obsolete cache generations under ADR 0007, bounded logs and diagnostics, explicitly disposable analysis artifacts, and explicitly disposable render candidates and abandoned working material.
- The operator explicitly manages: retained songs, generated cues, retained captures and takes, editable arrangements, approved creative material, archived songs and setlists, instrument installations, synthesis assets and, when introduced, AI models.
- **Imported material is two different things (owner decision 2026-12-26).** Transient imported USB cache content (the ADR 0006/0007 generations) stays appliance-managed under the unchanged cache retention, limits and active/previous protection. An imported song *explicitly retained* in the musical library is operator-managed: it is never deleted automatically because it is unused, old, unreferenced by a setlist or recoverable from an earlier USB stick, and leaves only through explicit, operator-approved storage management. An ordinary USB import is not an instruction to retain a permanent library copy.
- Automatic cleanup is never a mechanism for silently disposing of meaningful rehearsal work. A retained song or creative session is never silently deleted merely because it has not been used recently; the appliance uses no musical retention heuristic (age, recency, least-recently-used) on operator material. Backup evidence never weakens a protection.
- When storage cannot safely take new work the appliance refuses it, protects existing performance material and explains how space can be reclaimed. The operator never needs SSH, a shell, filesystem manipulation or manual directory cleanup for normal storage management.

#### 11.5.2 Main display storage indicator

The main operator display shows a compact storage indicator communicating the percentage of the filesystem used, the actual available free space, the storage health, and whether new storage-consuming work can currently be admitted. It uses the **measured** capacity, not the nominal 128 GB. Health: below 85 % used NORMAL, from 85 % LOW, from 95 % CRITICAL (owner-approved). The protected reserve and admission policy remain authoritative: when the reserve is reached before a percentage threshold the corresponding critical or write-restricted condition is reported immediately. The indicator distinguishes physical free space, space reserved for pending work, the protected minimum reserve, the space actually available for new Cue operations, Cue-managed reclaimable storage and filesystem usage outside Cue's management (which Cue cannot reclaim). A read-only indicator is available in every appliance mode. In PERFORMANCE warnings are persistent unobtrusive status indications: never a blocking modal dialog, never an interruption of audio, never an obstruction of GO, STOP or navigation, never a deletion or archival. Unavailable or stale information is UNKNOWN (not zero use, unlimited space or a healthy state), under the existing snapshot freshness contract (§10.3). The deployed `cue.status` v1 protocol and the deployed ZenPad application are not modified.

**The thresholds are a health signal, not an admission rule (owner decision 2026-12-26).** Admission is decided by the global reserve, the category ceilings, pending reservations and what the operation actually needs; it may be restricted below 85 % or 95 %, and CRITICAL utilisation alone does not prohibit an otherwise safely admitted operation. Reaching or threatening the protected reserve restricts unsafe writes immediately. The indicator's available-for-new-work figure and the admission decision come from the same accounting.

#### 11.5.3 Operator-facing storage management (logical, for V11)

A logical, not a file-manager, view in terms of musical entities (never paths, manifests, hashes, asset file names, database records or directories): an overview (capacity, used and free, safety reserve, pending reservations, protected and reclaimable material, health and admission); categories (imported audio, created songs and cues, working drafts and retained takes, published performances, instrument library, synthesis assets, AI models when available, temporary and cache data, system and other storage), never misleading or double-counted; musical content (songs and their cues, setlists, retained sessions and takes, archived content, backup freshness, protection status, actually reclaimable size) with the simple states *in current performance*, *required by a retained previous performance*, *used by another setlist*, *kept for editing*, *backed up*, *changed since backup*, *not backed up*, *eligible for archival*, *archived locally* and *currently in use*; and grouped operations (reviewing reclaimable material, selecting several eligible songs or drafts, archiving selected songs, removing disposable candidates, reviewing retained takes, removing or replacing instrument installations when implemented, opening the backup workflow). Operations whose implementation is absent are reported unavailable. The appliance determines and enforces every protection; the management device never calculates deletion eligibility. Reclaimable figures are physical bytes actually freed, counting shared assets once.

#### 11.5.4 Post-backup storage reclamation

A backup never deletes local content; backup and archival stay distinct. After a successfully completed and read-back-verified backup the operator may be offered the optional action **"Review material for removal"**, a navigation shortcut into the separate archival workflow, not part of the backup transaction. The completion information shows the exported selection and revision, the profile, the USB target identity, the verification result, the exported size, the eligible locally reclaimable size where available and the safe-media-removal status; the operator can dismiss it and retain everything. There is no default deletion action, no automatically selected material, no automatic reclamation and no combined backup-and-delete checkbox. The review states what the backup covers, what remains protected, which local bytes can really be reclaimed, which creative capabilities would be lost and whether the backup preserves playback only or also editable material. **A Performance backup is never presented as a full backup**; Full project backup remains the recommended default for long-term archival. Material not covered by the selected profile is classified not backed up and takes the established doubled confirmation (§11.4.6). A receipt proves a verification at that time, not that the medium still exists. Before any removal the appliance revalidates the revision, backup coverage, protection, reference counts and reclaimable bytes and obtains a separate explicit confirmation; if anything changed it refuses the stale decision and offers a fresh review. Active and previous performance material, pinned material, referenced assets and outstanding transactions stay protected and no confirmation overrides a protection. A failed, incomplete, cancelled or unverified backup never creates eligibility.

**Figures and confirmation (review of PR 27).** Material that cannot currently be removed reports zero reclaimable bytes everywhere (overview, entity list, previews, batch previews, post-backup review) from one eligibility rule; a shared asset is counted once and stays while a protected holder needs it; a mixed selection of protected and eligible items is not executable and is never silently trimmed. The post-backup review separates (A) removable bytes covered by verified backup evidence, (B) removable bytes not covered (for a Performance backup, the editable material, with the consequence that removing the whole song removes them too), and (C) protected bytes, and distinguishes the new backup from historical receipts, which still do not prove the medium exists. Removal of created or approved content with no verified backup of its current revision needs a doubled confirmation **owned by the appliance**: first challenge, recorded completion, a second, distinct challenge, revalidation, and only then execution; a caller-asserted flag is never evidence and the second stage cannot be reached directly.

#### 11.5.5 Shared accounting and admission

One authority: the USB cache is a category of the shared policy and its existing `cache.*` keys keep their meaning. The policy provides actual filesystem measurement, category ceilings (limits, not allocations; no speculative ceiling is approved), the global reserve, reservations for pending operations, peak write-footprint accounting including staging and temporary bytes, shared-asset accounting by content, protected and reclaimable physical bytes, explicit admission decisions with stable machine-readable refusal reasons, and registration of future categories without their engines existing. Units are bytes internally and GiB or MiB for presentation. A missing or failed measurement is never permission to write; new work is refused safely when admission cannot be guaranteed; existing playback is never blocked by storage pressure; storage state collection stays off the playback and HID paths.

**Accounting contract.** A filesystem reading is a snapshot: it reflects a committed write only if it began after the commit. Committed writes and residue left by failed operations stay counted as unobserved consumption until a later reading and usage scan include them (never counted twice); a delayed collector result never overwrites a newer one; a commit cannot exceed its reservation; the peak footprint counts against category ceilings; a failure releases only bytes actually reclaimed; health, the available figure and admission share one view. Writers recheck at write boundaries and treat ENOSPC as a normal failure; no userspace mechanism can exclude an unrelated writer between check and write.

#### 11.5.6 Publication contract for the next increment

Immutable build manifests; a verified asset dependency closure; protection of the active and previous build; explicit idle-only activation; rollback; recovery; and independence from creative components. The pinned normalisation gain (ADR 0022) of each asset is recorded in the manifest with the content identity, the exact approved playback gain and its measurement and policy provenance; a later configuration change never modifies a published build. Persistent prepared-show activation stays disabled until every ADR 0020 precondition holds. Composite scheduling is not part of V4.

**Retention is not publication or activation.** Four things are distinct: the retained library (committed songs, setlists, captures and takes, editable arrangements and layer stems, pins), published immutable revisions (independent of whether they are selected), the active selection and the previous selection; pending transactions protect what an admitted operation needs. Publishing never activates; activating never discards retained library material; an inactive published revision stays visible, reusable, exportable and protected. References are derived from the complete set of retention roots, and absence from the active and previous pointers authorises nothing; a reference the system cannot understand is never read as no reference (ADR 0036, Proposed).

### 11.6 Timing knowledge: retention, backup and restoration (logical contract of ADR 0040; V4.3 exercises it on reserved fixtures only, real timing storage is V4T)

*Logical requirements only. No file, field, serialisation or format migration is prescribed, persistence format 1 is not changed and nothing here is implemented.*

**What must be retained and where it sits.** Per song and per profile, in the operator's terms: learned timing observations (bounded); candidate timing profiles; approved timing profile revisions; profile provenance and confidence information; song and passage associations; per-layer timing behaviour; approved fallback behaviour; authored per-layer gain; and the **performance dependencies on approved profile revisions**. Approved profile revisions referenced by a retained or published performance revision, by the active or previous build or by a pending transaction are retention roots under ADR 0036 (derived references, conservative collection).

**Full project backup** (ADR 0031) preserves the editable and approved musical material, the relevant retained timing evidence, candidate and approved timing profiles, timing behaviour, provenance and layer gain settings.

**Performance backup** preserves: all approved playable assets; approved arrangements; **actual effective layer gains**; the approved timing profile revisions needed for playback; the timing behaviour and fallback contracts; the **required rhythmic reference capabilities**; and the output routing and device capability requirements. It does not require original learning recordings or any creative engine.

**Restoration and capability honesty.** A performance that needs a qualified rhythmic reference is distinguished from one that can stay free-running or use an approved fallback. A restored performance whose declared hardware requirement (reference input, output routing, supported combination) is missing **exposes the missing capability** and is refused or follows its authored fallback; it never silently substitutes different behaviour (ADR 0031's rule for device capability, extended). Restore never activates or plays anything.

**Storage management.**
- Observations and working timing data are bounded, with limits set by measurement; excess is condensed or refused, never grown silently; no continuous recording for timing.
- Approved timing profiles referenced by retained performances are preserved. Housekeeping never silently removes musical timing knowledge, and automatic deletion of approved musical material or approved profiles does not exist (§11.5.1). Operator-managed retention is understandable per song and per profile (§11.5.3 vocabulary).
- Transactional publication and recovery apply (§11.3, ADR 0036): a performance revision referencing a new profile revision is published like any other; an interrupted commit leaves the previous state.
- Backup freshness and integrity verification (§11.4.5, ADR 0037 read-back) include the timing revisions a revision depends on: a backup that lacks a needed profile revision is not a complete backup of that revision.
- The 85 % LOW and 95 % CRITICAL health thresholds, the authoritative reserve and the admission rules of §11.5.2 are unchanged.

**V4.3 does not need a timing persistence schema (owner decision O5).** V4.3 may start and complete without any concrete timing persistence format and without any adaptive timing capability. It verifies the storage, backup, restore and archive contract with representative fixtures or explicitly reserved future capability contracts and handles unknown or unsupported capability data explicitly (preserved, reported, never silently discarded or interpreted); all existing storage and backup integrity requirements are unchanged.

**Before any actual timing profile data is persisted (sub-wave V4T, not V4.3).** Persistence format 1 must not be silently mutated. Introducing timing data is an explicit implementation and compatibility decision (format identification, how older releases refuse or preserve it per ADR 0036, the archive manifest version and the "every release restores every earlier version" rule of ADR 0037) that needs its own review and the owner's approval, and **no actual timing profile data may be persisted before that format is decided and reviewed**. This change selects no schema.

**Decided architecture (Accepted ADR 0043, owner 2026-12-28).** [ADR 0043](../adr/0043-timing-profile-persistence-and-archive-compatibility.md) decides the format and compatibility strategy this section requires: timing documents as content-addressed objects and an immutable revision document binding the approved passage associations; an explicit, durable, one-way store format transition before any timing transaction (a store that never used timing stays format 1); archives written at the lowest compatible format without stripping dependencies; pins by identity and digest; derived retention roots; bounded observations; backup coverage and reconstruction identity extended for timing; explicit refusal by older releases; volatile operator status distinct from retained learning. Nothing is implemented or persisted, limits are provisional until the T0 measurement, T1 to T6 are not yet authorised, and A117 and A118 stay planned.

### 11.7 Storage domains: performance and creative storage (owner decisions D01 to D10, 2026-12-28; ADR 0044)

*Accepted product direction (ADR 0044, D01 to D10) and implementation decisions (I1 to I9); the software foundation (`cue/storage/domains.py`, optional separate `/etc/cue/storage.yaml`) is implemented and simulated-tested; the secondary SSD was provisioned on 2026-12-28 and is partially verified (a separate hardware record); promotion and any cross-filesystem durable transaction are planned and not implemented.*

The appliance may have two independent internal filesystems: **performance storage** (system, configuration, the USB cache, the authoritative store and everything a published performance depends on, backup receipts, bounded logs) and an **optional creative storage** (unpublished working material, captures and takes, instrument and sample libraries, synthesis assets, local AI models, disposable renders and caches, optional local recovery copies). No RAID, spanning, pooling or combined volume exists (D01, D02); creative storage is optional and never required for ordinary performance (D03, D09); every dependency of a published performance is on performance storage (D04); creative material is prepared on creative storage (D05) and reaches a performance only through controlled, verified promotion (D06). Accounting, admission, reserves and warnings are per actual filesystem (D07), with one accounting authority per filesystem, one category registry, identity-bound measurements, reservations bound to the authority that created them and no automatic fallback to primary storage (I3, I4, I9): the 85 % LOW and 95 % CRITICAL thresholds, reserve-first criticality and freshness apply to each independently; the performance reserve is unchanged and a creative reserve is independently configurable (initially 10 GiB); free space of one never admits work of the other; a missing creative filesystem is shown as unavailable, never as 0 % used; no combined percentage is the sole indicator; nothing is a modal dialog. Musical material stays operator-managed and disposable technical material appliance-managed (D08); a same-appliance recovery copy is supplemental and never a verified backup (D10); neither internal SSD is ever an import, export or preparation target. A promotion never removes its source because a copy reported success. A separate disk is not CPU, memory or I/O isolation (ADR 0025). The management-device storage view presents the two domains (plus songs and cues, creative sessions, instrument libraries, AI resources, backup and export) through additive, capability-gated fields; the status protocol and the deployed application are unchanged.

## 12. Configuration, security and diagnostics

- Retain YAML as human-readable appliance configuration. Introduce schema/version migration, typed ranges and validation with backward-compatible defaults. UI presents understandable settings rather than raw YAML editor.
- Separate global policy (storage, mode, preferred device profiles, defaults) from immutable setlist revision settings and device qualification metadata. Config changes require MANAGEMENT and idle, expected revision, explicit validation preview then atomic apply. Preserve prior known-good config and rollback; invalid candidate cannot replace current config.
- Settings affecting audio (normalization, gain, routing, formats, playback behavior) require revalidation of affected builds. Show if pending activation/re-publish/restart is needed; no changes to a playing cue. Settings cannot disable essential safeguards such as minimum reserve, command validation or safe boot.
- Backup media and archives are untrusted input on restore and privileged output on export: only the managed, narrowly scoped storage-operation boundary (ADR 0005 pattern) mounts or writes them, never the display or a shell; archive paths are validated against traversal, absolute paths, symlinks, device nodes and case or Unicode collisions; decoded and declared sizes are bounded; an unsupported archive version is refused, never best-effort read; an archive carries no secrets, no appliance identity beyond what restore needs, no network settings and no credentials (§11.4.3, A53, A54).
- Local service uses least privilege; only managed udev permission scope, read-only mounts for ordinary input media, not root shell or arbitrary file browsing. Treat USB media, filenames, codecs, backups, config, phone messages and AI output as untrusted. Bound parser/decode/render processes; protect against path traversal, symlinks, malformed content, oversized inputs and command injection.
- Pin or verify artifact versions and licensing. Maintenance/install/update explicitly allowed by owner when idle; no background package/model update, network login or cloud service requirement. Offline deployment bundle must include chosen dependencies or installed verified versions. No automatic SSH/deploy/reboot/real playback by coding agent without explicit operational authorization.
- Logs structured, rate-limited, rotated; distinguish discovery, verified mapping, session failure, command rejection, mode transition, publication, storage refusal, link loss and AI failure. Avoid uncontrolled full payload or raw audio in logs. Existing --diagnose remains read-only and must not open audio, grab HID or modify persistent store.
- Deterministic health codes drive display, supported by clear messages with action (e.g., connect qualified interface, select show, free protected assets via export). AI may explain codes in management only but cannot change severity/readiness or fabricate observations.
- System clock drift/CMOS reset must not create automatic audio or destructive cleanup. Keep monotonic runtime timing. BIOS must remain UEFI; power/boot/CMOS reliability and headless OS behavior are physical qualification.
- Shutdown is operator-initiated, bounded and fails silent: stop audio, cancel drafts safely, release controller/interface, commit/abort metadata, publish shutdown best effort. No requirement to perform manual destructive power interruption tests without approval.

## 13. Quality attributes and qualification

Functional tests in a devcontainer demonstrate correctness under simulated conditions; real hardware evidence is required for a supported performance configuration. Do not claim stage-ready from tests with null audio. Test the exact commit, OS/kernel, device profile, cable length, interface firmware/config, controller mapping and setlist.

### 13.1 Proposed acceptance targets to refine on the OptiPlex

| Attribute | Starting target / measurement |
|---|---|
| Cold boot | 3 sequential boots with network absent, monitor/keyboard absent when actual pedal available; aim for READY within 30 s with cached set and qualified device; record actual cold times and explicit NOT READY cases |
| GO responsiveness | Aim p95 ≤ 100 ms from debounced press to first scheduled audible frame for preloaded assets, not counting authored silence, fade or instrument attack; measure loopback with timestamped stimulus |
| STOP responsiveness | Aim p95 ≤ 100 ms to begin requested fade/cancel; hard abort aim ≤ 100 ms to silence at interface, excluding hardware buffer/tail; normal release ends within authored max plus measured backend latency |
| Layer timing | Same-clock start offsets within one processing block and aim ≤ 1 ms measured alignment for simultaneous prepared stems; no accumulating drift during long loops |
| Audio stability | No observed xruns, dropouts, clipping or unintended outputs during representative 60-min mixed-cue soak, including imports/status/phone disconnect; record measurement method |
| Isolation | AI/creative worker failures and stalled controller/status transport cannot perturb PERFORMANCE playback/STOP; no creative model memory/compute required during performance |
| Freshness | 4 Hz status target, unknown/stale after 2 s without progression; no false live indication after malformed/replayed traffic |
| Storage | All writes admitted against budgets/global reserve; repeated sessions/imports/crashes cause bounded growth; no manual routine cleanup |
| Creative latency | Offline analysis/render duration and real-time factor measured by task; suggested initial goal a 30-second isolated passage rendered in ≤ passage duration for basic engine, model intent response ≤ 15 s for typical short prompt; benchmark rather than promise |
| Real-time creative | Test and document round-trip latency and pitch tracking quality; aim for usable playing response chosen by band (initial exploratory goal ≤ 30 ms for simple DSP, excluding musically deliberate delays); if not achieved, disable that live feature and retain capture-first |
| Resource headroom | Record peak and sustained CPU, available RAM, swap, disk and temp bytes on target; initial goal no swap pressure or real-time underruns during performance, memory/disk budgets enforced for workers |
| Adaptive timing *(accepted, not implemented, ADR 0038; no value is proposed)* | Every bound is **measured, not assumed**: permitted tempo variation, tempo-correction rate, phase correction, time on last-known-good evidence, recovery, reference latency, estimator and per-adaptive-layer cost, single-core saturation, worst-case processing time against buffer deadlines, xruns, thermal behaviour over prolonged operation, RAM and swap, combined adaptive and free-running layers on Bus A and Bus B with display and controller USB traffic. STOP responsiveness and the GO and STOP targets above are preserved with adaptation active; a target that cannot be met disables the adaptive feature (the authored fallback or refusal applies), never playback |
| Power/cabling | Management device (ZenPad) display continuously usable and maintaining charge over representative 2–3 h rehearsal on qualified 2 m and 10 m cable solutions; storage/depletion and reconnection tested |

Targets are proposed and need measurement before being elevated to contractual hardware support. Software must fail closed even when a timing target cannot be met. A separate measurement rig can be used in qualification; it is not a production dependency.

### 13.2 Acceptance matrix

A107 to A127 (2026-12-27; A125 to A127 added by the PR 29 remediation) add the REHEARSAL mode, the shared musical clock and rhythmic reference input, opening cues, per-layer timing behaviour, safe degradation, rehearsal learning and timing profiles, timing contexts, per-layer gain and headroom, timing knowledge in backup and storage, workload protection and the three hardware qualifications (§4.2, §7.5, §7.6, §8.12, §11.6); A104 to A106 add the V4 storage indicator, operator-facing storage management and post-backup review (§11.5). A23 is the baseline backup and restore check; A39–A55 refine it for export, archival and restoration (§11.4). A56–A73 cover the instrument library, non-destructive layer editing and musical context (§8.5 to §8.7, §10.4), A74–A81 advanced synthesis (§8.8) and A82–A85 the consolidation remediation (context precedence and change, the operation admission matrix, the candidate-to-available lifecycle and profile versioning). A86–A103 cover creative sessions, persistent review and the owner decisions OD-01 to OD-04 (§8.10, §8.11); the multi-cue rehearsal with the band is qualified under A30. All rows below are **NOT RUN for this specification**. Existing M1–M5 acceptance remains mandatory; this matrix supplements it. Evidence must include test IDs/logs, observed audio/loopback where appropriate, configuration and build hashes, actual outcomes, and blockers. Each development milestone provides automated positive/negative/fault-injection tests plus matching docs; no indefinite "will test later" stage-ready claim.

| ID | Scenario / expected result | Evidence |
|---|---|---|
| A01 | Existing root-only stick, numeric padding widths and alphabetical names; no subfolder import; same deterministic ordering and current valid formats | Regression + real FAT32/exFAT |
| A02 | USB-only import while idle activates silently; while playing defers until idle; invalid/power-interrupted replacement leaves previous valid cache | Automated fault injection + physical approved tests |
| A03 | Boot restores supported legacy/published set without playing; without media/device reports reason; no network, console or phone required | Physical cold boots |
| A04 | One GO, held/repeated key, stale SYN/reconnect, racing GO/NEXT/import; at most one logical cue and correct selection | Automated deterministic races + real HID |
| A05 | STOP raw one-shot re-arms; natural completion arms next; previous from COMPLETE restores final; reset/next never play or interrupt; no wrap | Regression + pedal |
| A06 | Published show survives removal of original stick and cache eviction; inserting another USB does not change show | Integration + physical stick |
| A07 | Composite cue: one GO simultaneously starts sample on A and texture on B, correct L/R, no bleed, fixed delayed piano offset | Real four-channel loopback/listening |
| A08 | Finite sample finishes while required loop continues; current cue remains PLAYING. STOP cancels all pending starts, ends loop with bounded release, then arms correct next/same cue, no sound until new GO | Integration + physical |
| A09 | STOP during STOPPING hard-aborts safely; arm policy as approved; GO ignored during fade; no orphan processes or later delayed sound | Fault injection + loopback |
| A10 | Repeated seam playback, intro/loop/outro sequencing, stop mid-intro, stop near seam, very long loop and all-required-layer completion | Buffer tests + listening/60-min soak |
| A11 | USB audio device missing, incompatible 2-channel path for 4-channel cue, ambiguity, extra interface mid-cue, real bound-device removal, transient discovery error, replug | Simulated + actual multiple interfaces |
| A12 | Swap qualified interface profile while idle, verify physical output channel map. No fallback/downmix/mix onto wrong FOH channel | Physical interface profiles |
| A13 | Level analysis normalizes loud sample down, leaves quiet sample non-amplified, handles silence/invalid analysis; original digest unchanged; policy change not mid-cue | Known wave fixtures + listening |
| A14 | Combined bus peak/headroom check with overlapping loop crossfade and simultaneous layers; no digital clipping in approved arrangement | Render/loopback measurement |
| A15 | Arm capture, pedal GO/STOP, selected DI input only; no unintended pass-through; no capture in PERFORMANCE; canceled/failed job produces no valid asset | Physical isolated sends + faults |
| A16 | One capture supports multiple distinct interpretations: sparse clean piano, dark texture, both; all individually auditionable; low-confidence notes rejected/flagged | Target audio fixtures + musician acceptance |
| A17 | Imported sample serves as creative reference, original bytes untouched; resulting approved local stem plays in sync on other bus | Integration + physical |
| A18 | AI prompt produces validated draft or clear clarification; unsupported terms, invalid schema, oversized answers, injection/malicious commands rejected; manual recipe path still works | Offline quality corpus + adversarial tests |
| A19 | Start/stop optional live generation with pedal, capture bounded, audition controlled, release tails end; resource pressure disables/aborts live feature without affecting published show | Qualification gate only |
| A20 | Publish immutable arrangement, reproduce exact rendered bytes/playback across reboot with model/AI disabled; active/previous rollback valid | Digest comparison + physical reboot |
| A21 | Crash or ENOSPC at each capture/render/publish/activation boundary, corrupt asset/manifest; no partial activation, current build protected | Deterministic fault injection + non-destructive real cases |
| A22 | Many imports plus creative takes/analysis/candidates/logs; quotas/reservations bound usage; protected dependencies never evicted; refuse write when only protected content remains | Stress test, realistic byte sizes |
| A23 | Phone asset manager shows protected/reclaimable bytes; explicit deletion rejects referenced asset; verified backup export + restore in fresh test instance; no write to source USB | Integration + removable media |
| A24 | Settings invalid value/revision/race while playing rejected; staged YAML valid change/rollback survives restart; show keeps pinned audio gain until republished | Automated + UI |
| A25 | Mode switch blocked while active; held pedal crossing transitions sends no new command; creative jobs stopped before performance; no playback on mode change | Deterministic tests + HID |
| A26 | Phone disconnection/stalled USB service, stale/duplicate/reordered/malformed messages, reconnect, phone crash; current playback unchanged, pedal STOP works, status unknown until fresh snapshot | Protocol tests + real cable |
| A27 | Dedicated ZenPad kiosk, no network/no lock, startup and reconnect; charge sustained at 2–10 m; after one week/month storage or depletion safe recovery/documented operator action | Physical phone/cable/power |
| A28 | AI worker absent/crashed/high-load in CREATIVE; no AI process needed for performance, prepared release plays without any model or internet | Fault injection + physical |
| A29 | Export/publish/diagnose and logging contain no unapproved sensitive paths or commands; malformed USB/backup/metadata rejected; least-privilege controls | Security and operational tests |
| A30 | Full band rehearsal: create/capture/generate, approve/publish, return to PERFORMANCE, play composite cue with real FOH/recording sends, repeat/navigate, stand by silently for arbitrary duration | Operator/band acceptance |
| A31 | Full offline concert dry run: no creative jobs, no keyboard/monitor or network; repeated GO/STOP, external FX on B only, telephone disconnected during performance, normal shutdown | Physical rehearsal-length soak |
| A32 | Approved deployment and rollback of compatible config/assets/database; prior release can still run original USB workflow; no automatic reboot/playback | Operator-run deployment evidence |
| A33 | Spatially distinct layers (e.g. piano slightly left, synth centred) render with the intended placement; source audio bytes unchanged | Render analysis fixtures (per-channel energy) + listening |
| A34 | Approved stereo movement reproduced in PERFORMANCE with AI and creative engine absent and phone disconnected; no generation, bit-identical to approved asset | Digest comparison + physical |
| A35 | Imported stereo sample keeps its image while a moving atmospheric layer plays on Bus B; independent physical L/R on both buses; attenuation-only gain preserves L/R balance | Fixture analysis + real four-output loopback |
| A36 | Stereo-required cue refused when routing is unavailable or only mono/shared; no mono or alternative output chosen; explicit verified mono routing or separately prepared version is the only way to play on mono FOH | Simulated + physical interface profiles |
| A37 | Stereo loop and release continuity: both channels validated, discontinuities, per-channel and combined peaks and phase cancellation identified; tails end on both channels | Fixture tests + 60-min soak listening |
| A38 | Mono audition in CREATIVE does not alter stored asset or performance routing; musicians confirm the contribution survives from different positions | Operator/band acceptance |
| A39 | Export a USB-only setlist to a backup device: the original import stick is not written or modified, the archive verifies and a restore reproduces the same cues in the same order | Integration + removable media |
| A40 | Export a composite setlist of imported and generated stereo audio; the archive holds the finite approved assets, the cue and layer structure and the playback instructions, and the receipt names the exported revision | Integration with fixtures |
| A41 | Independent Bus A and Bus B, layer offsets, loop regions and crossfades, intro/sustain/outro behaviour, STOP behaviour, effective gains and authored stereo placement survive export and restore bit-identically as playback instructions | Digest and manifest comparison + simulated playback equivalence |
| A42 | Restore a Performance backup into a clean compatible Cue instance with no AI, synthesis or rendering component, no network and no original stick; it plays the approved revision after explicit activation | Clean-instance integration + physical when a clean appliance is available |
| A43 | Restore a Full project backup and continue creative editing: recipes, retained sources and editable arrangement are present and a new revision can be authored without altering the restored published one | Integration with fixtures |
| A44 | Export one song, restore it into a different setlist without restoring unrelated songs; identity, cues and playback semantics are preserved and no other song is touched | Integration with fixtures |
| A45 | Export is refused before writing when the target capacity cannot hold the calculated asset closure plus overhead, or when local staging or the free-space reserve would be violated; nothing is written and the reason is shown | Simulated capacity + removable media |
| A46 | USB removal, write error or disk exhaustion during export leaves the local library, published builds and previous valid receipts intact; the partial archive is marked incomplete and never reported as a valid backup | Deterministic fault injection + physical removal |
| A47 | Corrupt, truncated, incomplete or checksum-failing archives, and archives missing a required dependency, are rejected on restore with nothing staged into the library and no silent substitution of audio | Corpus of damaged archives |
| A48 | Deletion or archival of assets referenced by an active or previous published revision, a pinned asset or a pending transaction is refused, including when a verified export exists | Automated + fault injection |
| A49 | Archive an obsolete song: only bytes with no remaining protected reference are reclaimed, shared bytes stay, the displayed reclaimable figure equals the bytes actually freed, and, for created or approved content with no verified export of the current revision, removal needs the doubled confirmation and is refused without it | Accounting tests with shared-asset fixtures |
| A50 | Editing or republishing a song marks it modified since its last verified export; backup evidence is bound to the exported revision and closure and the summary counts such songs correctly | Automated |
| A51 | An archive with an unsafe path (traversal, absolute, symlink, device node, name collision) or an unsupported or newer archive version is refused before any write outside the staging area | Adversarial archive corpus |
| A52 | Export, restore, archival and every destructive storage operation are refused while a cue is STARTING, PLAYING or STOPPING and in PERFORMANCE; none starts audio or changes the armed cue; the mode transition into PERFORMANCE is blocked while one is in progress | Deterministic state tests + HID |
| A53 | Restore a previously archived song after its local assets were removed: it reproduces the approved playback behaviour, restoring never overwrites a newer local revision and identity or revision conflicts are resolved by explicit operator choice | Integration round trip |
| A54 | An export completes under local SSD pressure without violating the minimum free-space reserve and without large temporary local copies of the archive; an export that cannot is refused | Storage stress with simulated capacity |
| A55 | A backup device never replaces the active setlist: inserting it, restoring from it or removing it changes no active selection and starts no audio; a setlist stick is never offered as a backup target and an archive is never imported as a stick | Simulated media + removable media |
| A56 | Free, versioned acoustic instruments are provisioned explicitly and idempotently from a local source and used with no network; digests, licence and attribution are recorded; nothing is downloaded, updated or replaced at start-up, in rehearsal or in PERFORMANCE | Fixture library and fake renderer; physical provisioning on the OptiPlex (A61) |
| A57 | A missing, corrupt or incompatible instrument is reported with a stable reason; no other instrument is substituted silently, and simulated mute filtering is never presented as a sampled mute | Fixture catalogue |
| A58 | An instrument installation that would violate category or global admission (counting archive, extraction, scratch and concurrent reservations) is refused before any write; an interrupted installation leaves the previous state | Simulated storage and fault injection |
| A59 | PERFORMANCE plays approved audio with no instrument library, sampler or renderer present; removing an instrument shows the editing it ends first and never breaks an approved or published asset | Simulated removal + digest comparison; physical reboot |
| A60 | Declared instrument capabilities constrain valid recipes and layer edits; a request outside them is refused or reported, not approximated | Fixture catalogue and recipe corpus |
| A61 | Instrument qualification keeps loading, rendering and articulation, resource suitability, licence suitability and musical quality separate; clean audition WAVs from original reference phrases at comparable levels are produced and compared; qualified, unqualified and gap instruments are listed honestly | Software evidence per instrument + operator and band audition on the OptiPlex and monitoring rig |
| A62 | Disabling a layer removes it from the draft audition and retains its recipe and stem; re-enabling restores the same audio bytes; removing a layer reference does not delete the asset | Fixtures with digest comparison |
| A63 | Adding a layer or regenerating one layer leaves every unrelated stem byte-identical; changes are classified as mix rebuild, stem reprocessing, new performance or dependent invalidation; a shared-effects rebuild never regenerates unrelated performances | Fake renderer with recorded invocations + digest comparison (I21) |
| A64 | A locked layer survives manual regeneration and AI-assisted requests until explicitly unlocked or replaced | Fixtures and fake model |
| A65 | Retained candidate arrangements are compared and restored by reusing existing stems; a cancelled or failed render leaves the previous usable draft intact | Fixtures and fault injection |
| A66 | Editing a published cue creates a draft and never modifies the published revision; layer, instrument and regeneration commands are refused in PERFORMANCE with a stable reason code and no pedal combination exists for them | Simulated commands and mode admission |
| A67 | Storage cleanup preserves protected and shared stems and never removes factory instruments; explicit instrument removal is the only path | Stress with simulated storage |
| A68 | Full project backup restoration continues layer editing where its dependencies are available and reports the limits where instruments or sources are missing; a performance backup restores a playable published performance with no creative engine, instrument library or model, and never regenerates approved audio | Simulated media + clean-instance restore |
| A69 | A single detected pitch does not establish a scale, and a power chord establishes neither major nor minor; automatically inferred context is reported with its confidence and never as fact when evidence is insufficient | Analysis fixtures |
| A70 | Tonal ambiguity is reported with uncertainty; a chromatic pitch collection is a valid generation source; explicit scale-constrained generation respects the chosen pitch collection; an operator override takes precedence over an inferred context | Fixtures and recipe validation |
| A71 | Different passages of one song may use different harmonic contexts and different layers different strategies; a non-tonal layer ignores scale information; controlled dissonance requires an explicitly supported strategy and bounds; insufficient confidence can yield a silent contribution; manual interpretation works with no AI | Fixtures; musical acceptance with the band is separate (§13.3) |
| A72 | The management device lists instruments, layers and musical context with checkbox-style layer controls and shows storage consequences, exposing musical concepts only, on API 21 and x86 | ZenPad (V11) |
| A73 | Constrained AI change requests (keep everything except the trumpet; add sparse piano in the gaps; replace the trumpet with French horn; different cello interpretation; reduce the piano; preserve locked layers) resolve to validated draft commands, never alter protected layers, delete assets, approve or publish, and unsupported requests are reported | Fake model corpus and adversarial tests |
| A74 | Synthesiser engine qualification covers offline and headless operation, compatibility with the Cue architecture, OptiPlex CPU and memory, stereo, programmatic preset and parameter control, factory presets and wavetables, licensing including commercial use of rendered audio, reproducibility and version pinning, failure isolation, and installation and recovery; no engine is committed beforehand and one versatile engine is preferred | Software evidence (I23) + OptiPlex measurements (I24) |
| A75 | The synthesis profile registry is independent of the engine: a profile resolves to bounded engine parameters, an engine change keeps profile identity, and a profile the engine cannot reproduce is reported unavailable, never approximated | Fixture registry and fake engine |
| A76 | Sound evolution (timbre, modulation, envelope, harmonic complexity, tension, density, width and movement, pitch instability, reverb and delay, dynamics over time) is bounded in range and rate; out-of-bounds requests are refused; restraint limits keep a layer from competing with the band | Fake engine and range corpus; rendered-fixture metrics (I25) |
| A77 | Sampled and synthesised layers share one editable model (add, remove, enable, disable, lock, selectively regenerate, level, placement, audition, independent instrument and profile choice, unaffected layers preserved) and a synthesised layer records engine version, profile and preset, parameters, asset references, musical context and seed; a different engine version never replaces an approved stem silently | Fake renderer with digest comparison |
| A78 | Operator descriptions become validated combinations of synthesis profiles, musical constraints and bounded parameters without exposing the engine's full parameter space; unsupported requests are reported; manual selection works with no AI | Fake model corpus and adversarial tests |
| A79 | Synthesis engines, presets and wavetables are a managed asset category (about 1 GiB initial budget) with recorded provenance, licence, checksums and versions, provisioned offline during installation or maintenance, admitted against storage policy, never evicted by cleanup, removable only explicitly with consequences listed, and never downloaded at runtime | Simulated storage, fixtures and a network-denied run |
| A80 | PERFORMANCE plays approved rendered audio with no synthesiser engine, presets or AI present; an engine crash or hang in CREATIVE ends the job and leaves the previous draft intact; generated atmospheres keep stereo routing independent of USB setlist audio | Simulated engine failure and routing (physical routing: A35) |
| A81 | Engine rendering resources and each atmospheric category are measured and auditioned on the OptiPlex and rehearsal rig, including restraint against the band | OptiPlex measurements + operator and band audition |
| A82 | Explicit operator constraints outrank automatic inference per field in the order layer, cue or passage, song, inferred (by specificity and confidence), none; incompatible combinations are shown and same-level explicit conflicts refuse generation; a context change never alters locked stems, flags differing layers, leaves published material immutable, and regenerates only layers the operator selects, for manual and AI-assisted operations alike | Fixtures and fake model |
| A83 | The operation admission matrix (§10.4) holds: creative operations only in CREATIVE, provisioning, removal and replacement only in MANAGEMENT while idle, read-only inspection authorises nothing, every refusal has a stable reason code, and the behaviour is identical for every transport and controller with no path around appliance-side validation | Simulated controller, keyboard adapter and command-admission tests |
| A84 | Candidate investigation, temporary hardware qualification, technology selection and production provisioning stay distinct (§8.9): a candidate is evaluated without being provisioned for production, contract and fixture work never waits for a candidate, and an unqualified or unselected engine or instrument is never offered as production-ready | Document and catalogue-state tests; operator-run temporary OptiPlex evaluation record |
| A85 | Profile identity, profile definition version, engine-specific mapping version, engine version, preset and asset digests, resolved parameters, context and seed are distinct; an upgrade never changes what an existing recipe resolves to; stems stay usable when original dependencies are missing, with regeneration limits shown and any regeneration an explicit new candidate | Fake engine and renderer with versioned fixtures |
| A86 | A Creative Session is scoped to a song or provisional draft, holds planned cue slots, captures, takes, jobs and candidate references, can be interrupted and resumed, is bounded by the storage policy and is neither an approved nor a published arrangement; a cue slot is an authoring target that never becomes a playable cue because a capture exists, and the session, slot, capture, take and candidate concepts reconcile with the existing domain model without duplicate entities | Fixtures and fake controller |
| A87 | Planned capture: GO captures the armed slot, STOP finalises it and, in an explicitly selected sequential workflow, arms the next slot without starting anything; the end of the sequence neither wraps nor creates a cue and waits for an explicit continue, repeat or review; an earlier slot can take another capture without touching existing takes | Simulated controller and fake input |
| A88 | Exploratory capture creates deterministic temporary labels over stable identities with no required name, instrument, intent, scale or recipe; passages can be renamed, associated, retained, reused or discarded safely afterwards; no take is ever replaced silently; interrupted or failed captures create no successful take; no section name is inferred without confirmation | Fixtures and fault injection |
| A89 | Creative intent inherits song, then cue, then layer with explicit-over-inferred precedence (§8.7.3); a change to inherited intent never modifies rendered audio, locked layers or published material, surfaces affected drafts and requires explicit regeneration | Fixtures and fake model |
| A90 | The rendering policy is explicit and visible; deferred (proposed default for multi-cue sessions) starts no heavyweight job on STOP and does not block successive captures; immediate follows capture finalisation; generation can be requested for a capture, a cue, a subset or all eligible pending cues; a capture without sufficient intent or recipe stays pending and generates nothing | Fake worker and fixtures |
| A91 | At most one foreground capture or audition and one heavyweight job; queues are bounded; a queued job does not start when it would interfere with a capture, violate storage admission, use invalid sources, target a stale revision or when CREATIVE was left; a failed render keeps the source capture and unrelated candidates reviewable; STOP is contextual and never cancels the queue; cancelling a capture, an active job, a pending job and a session are distinct and never delete retained source material; nothing plays when rendering finishes | Fake worker, fault injection and simulated load (isolation: A28) |
| A92 | Session limits (capture duration, captures per session, session storage, pending jobs, job duration, retained alternatives) bound growth and admission; interrupted captures and jobs recover without exposing incomplete assets; after unexpected shutdown the appliance is silent in PERFORMANCE, committed captures and session state are preserved, nothing resumes automatically and the operator can explicitly continue; full project backup keeps retained session material where supported and a performance backup never depends on it | Simulated storage, fault injection and simulated media |
| A93 | The foot controller contract holds for planned, exploratory and audition contexts: no combination or long press, fresh edges, mode and epoch validation, held-button and reconnect protection, serialised admission; a display or transport failure never starts a capture, advances a slot or starts audio; an active capture stays bounded and stoppable by the physical controller | Simulated controller; physical pedal and cable pull on the OptiPlex |
| A94 | Completing a session never approves, publishes or activates anything; the operator explicitly chooses which arrangements become cues; final cue order is explicit and independent of capture order; PERFORMANCE plays approved bytes with no session, capture, generation or worker dependency | Fixtures; physical reboot (A20) |
| A95 | The management device offers session preparation, capture view (with the listed prominent items and no touchscreen between passages) and session review and library workflows, exposing musical concepts only, on API 21 and x86 | ZenPad (V11) |
| A96 | Persistent review browses songs, sessions, passages, drafts, candidates, approved and published cues, layers and takes with visible version identity; works after a restart and without an active session, input source, import stick, AI model or the original sampler or engine when rendered audio is retained; playing audio never creates a revision | Fixtures with a restart and a network-denied run |
| A97 | The seven listening perspectives are available (source capture, one layer, the complete atmosphere, an imported asset alone, a composite cue, retained candidates, approved and published cues); a generated atmosphere is heard without the source or live input; temporary solo and mute change no stored layer state, recipe, approval or build; selection and navigation never start audio | Fixtures and simulated engine |
| A98 | Authored cue preview reproduces finite playback, delayed starts, stereo positioning, loops, sustained layers, release and stop and composite scheduling without altering the performance version; an indefinite cue stays stoppable within the audition safety bounds; audition uses an audition level independent of published gains and keeps Bus A for imported samples and Bus B for generated atmospheres | Simulated engine (V5); physical routing A35 |
| A99 | Audition and review are CREATIVE operations: refused while PERFORMANCE playback is active, never concurrent with it, never activating another build, advancing the setlist, changing the armed cue or the performance profile, modifying approved audio, publishing a draft or requiring regeneration; the previous performance selection is intact on the explicit return to PERFORMANCE; raw source audition uses an explicitly selected safe route and live monitoring is never enabled automatically; listening never approves or promotes | Simulated modes and fixtures; physical interface (A35) |
| A100 | A provisional song draft can be created, named, retained and developed (captures, takes, draft cues, creative approval) entirely in CREATIVE, persists across sessions and restarts, is absent from the published library, setlists and builds, and is published only by the explicit MANAGEMENT workflow; creating, naming, approving or completing it publishes or activates nothing; ADR 0017 guarantees are preserved | Fixtures and simulated modes |
| A101 | Authored creative cue preview is integrated at checkpoint IC1 using the V5 scheduling semantics (offsets, finite and indefinite playback, loops, releases, stop behaviour, spatial placement, routing where supported) with no separate scheduler, no publication, and no change to the selected build, armed cue, setlist position or published assets; V7 direct listening and V5 scheduling are developed independently | Simulated engine; physical routing (A35) |
| A102 | STOP targets the foreground operation only (capture, live generation, audition, explicitly selected foreground generation); background generation, pending jobs and idle are unaffected; foreground status is explicit and visible and distinct from background, pending and cancelling states; explicit management-device cancellation of selected pending or background jobs preserves sources and unrelated candidates, leaves no partial valid asset and starts no playback; PERFORMANCE termination is unchanged | Simulated controller and fake worker; physical pedal (A93) |
| A103 | Explicit stereo audition on a qualified stereo-only interface and authored multichannel audition are distinct, validated before audio and refused when unqualified or invalid; temporary stereo composite preview is bounded, attenuation-only, labelled as an audition representation and does not validate bus separation; published routing, performance builds and the performance selection are never changed; a multichannel performance build is still rejected on insufficient outputs; USB-only stereo playback is unchanged | Simulated interface profiles; physical stereo-only interface (A35, I27) |
| A104 | The storage indicator reports NORMAL, LOW and CRITICAL at exactly 85 % and 95 % of the **measured** capacity, reports CRITICAL and write-restricted as soon as the protected reserve is reached (before 95 %), distinguishes physical free space, pending reservations, the reserve and the space available for new work, shows UNKNOWN for missing, failed or stale information, is available read-only in every mode, and never interrupts audio or obstructs GO, STOP or navigation | Deterministic simulated measurements and state tests; the display itself is physical (V11) |
| A105 | Storage is presented as musical entities with the protection and backup states of §11.5.3; protected material cannot be selected for removal; reclaimable figures count physical bytes once (shared assets, batch selection); removals are MANAGEMENT-only, idle-only, revalidated against a fresh review and refused when stale; automatic housekeeping removes only disposable technical artifacts | Automated over simulated inventory and a simulated executor (destructive capability itself is V4.3) |
| A106 | A verified backup offers an optional, dismissable review for removal; a failed, incomplete or unverified backup creates no eligibility; Performance and Full backup coverage differ and are never conflated; a modified revision inherits no evidence; confirmation is bound to the exact revision, scope and consequences; removal without a verified backup keeps the doubled confirmation; no confirmation overrides a protection | Automated over simulated receipts (export itself is V4.3); removable-media evidence is A42, A46 |
| A107 | REHEARSAL is a distinct mode: entered and left only explicitly while idle, never at cold boot, increments the control epoch, needs fresh edges, never starts playback, recording, generation or estimation-driven audio, adds no pedal combination, survives display disconnection unchanged; the mode and operation admission matrix (§10.4, summarised in §4.2) admits exactly the listed operations per mode and refuses the rest with stable reasons; V1 USB-only operation is unchanged | Mode and admission tests with simulated commands (extends A25, A83); real-pedal edge behaviour A25 |
| A108 | One shared musical clock distinguishes the sample clock, elapsed time, tempo, beat phase, anchored musical position and confidence; every timing-sensitive layer of a cue follows it; it never replaces sample-frame scheduling; tempo and phase are never snapped; half-time and double-time ambiguity, sparse input, fills, pauses and slow tempo are represented, not assumed away; no false precision is reported The musical clock keeps tempo, observed pulse, beat phase, authored anchor, provisional GO anchor, separate tempo and phase confidence and evidence freshness distinct; a learned tempo never establishes beat phase (§7.5.3, §7.5.10). | Deterministic simulated timing traces against a reference clock implementation; no estimator technology implied |
| A109 | The rhythmic reference input is explicit and selected by the operator, excludes Cue's own return, is never passed through to an output, distinguishes presence from reliable timing and reports absence, clipping, insufficient level and insufficient confidence; Bus A and Bus B stay independent; a replaceable interface changes no cue behaviour | Simulated input and interface profiles; physical routing is A123 |
| A110 | Opening situations A (band already playing), B (start with the band from an approved prior) and C (start before the band under an approved opening strategy) behave as §7.5.5; a timing-sensitive opening with no eligible tempo source is refused or follows its authored fallback; no BPM is ever invented or hard-coded. Opening by layer class (§7.5.5): a free-running layer starts without evidence; a pulse-following layer starts on an eligible tempo source; a beat-synchronised layer needs an eligible tempo source **and** measured phase or an authored provisional anchor strategy, and is refused on tempo alone or on a GO anchor alone. | Simulated traces; opening fixtures |
| A111 | Each layer has a timing behaviour (FREE_RUNNING, PULSE_FOLLOWING, BEAT_SYNCHRONISED) recommended from its musical role and overridable by the operator before approval; explicit intent outranks inference; the class is not a property of an instrument; it never changes in PERFORMANCE; existing arrangements and raw USB cues are free-running | Fixture arrangements; editing tests (CREATIVE) |
| A112 | Loss of timing evidence activates only the approved degradation strategy; nothing is silently held at a wrong tempo, muted, substituted, retimed, triggered or advanced; an unrecoverable essential loss stops the cue safely and is treated like required-layer failure (ADR 0018: no completion, re-arm, no advance); recovery never starts audio or an omitted cue and returns to adaptation only gradually and as authored Failure behaviour is decided per layer from class, fallback and importance by the table of §7.5.12 (missing input, tempo without phase, late phase, stale evidence, disagreement with the profile, ambiguity, overload or clipping, resource exhaustion, loss and reacquisition); no global fallback. | Simulated loss, clipping, false-onset and recovery traces; state-machine tests |
| A113 | Learning happens only in REHEARSAL, from bounded volatile evidence committed while idle; repeated rehearsals refine **candidate** profiles; an anomalous or unreliable run cannot replace established knowledge; nothing alters an approved profile except an explicit approval; approval, trial and return to an earlier revision work; PERFORMANCE persists nothing about timing; reset is an explicit MANAGEMENT action An unapproved candidate may be selected for evaluation in REHEARSAL, never enters PERFORMANCE and never bypasses minimum confidence (§8.12.8); approval is while playback is stopped and never modifies a published revision (owner decision O4). A selected, eligible candidate may serve as a temporary timing prior in REHEARSAL only (§7.5.5a): same song or passage, explicit selection, known provenance, same confidence, freshness and safety requirements, tempo only and never beat phase, cleared when the evaluation ends or REHEARSAL is left; it is never usable in PERFORMANCE before approval, publication and activation. | Fixture observation sets; profile lifecycle tests over the store (V4 contract part); real learning is later |
| A114 | Song-level, cue-level and passage-level timing contexts are separate; silent intervals between cues are valid; bounded estimation while silent happens only for an explicitly armed timing-sensitive song and never triggers anything; repeating, RESET or navigation and selecting another song invalidate stale timing context | Simulated sessions; navigation and invalidation tests |
| A115 | Per-layer gain is a bounded dB parameter of each enabled layer with stable identity; audition-only gain, mute and solo are distinct from stored edits and never persist; a gain-only or timing-behaviour-only change reuses every unchanged stem byte for byte; published gains are pinned and immutable; no gain change to an active published arrangement in PERFORMANCE Gain is attenuation-only (owner decision O6): reduction, restoration toward unity and mute are admitted, a value above unity is refused, and no hidden makeup gain exists. | Layer-editing fixtures with digest assertions |
| A116 | Combined bus headroom and peaks are validated, including authored gains, normalisation, worst-case loop overlap, release tails and the extremes timing adaptation can reach; violations are findings, not automatic gain changes; no amplification beyond attenuation-only guarantees without an approved, bounded policy No amplification beyond unity exists to validate (owner decision O6). | Per-channel and combined peak validation on fixtures including simulated adaptation extremes (extends A14, SP-30) |
| A117 | Full project backup preserves editable and approved material, retained timing evidence, candidate and approved profiles, timing behaviour, provenance and gains; Performance backup preserves assets, arrangements, effective gains, the approved profile revisions needed, timing and fallback contracts and the declared reference and output capability requirements, with no need for learning recordings or creative engines; a restore on an appliance lacking a required capability exposes it and refuses or follows the authored fallback and never substitutes silently | Round trip on fixtures and simulated media (extends A39 to A55, A68); clean-instance restore A46 |
| A118 | Timing observations and working data are bounded; approved profile revisions referenced by retained or published revisions are protected; housekeeping and storage pressure never silently remove musical timing knowledge; retention is understandable per song and per profile; the 85 % and 95 % thresholds and the reserve are unchanged; backup freshness includes the timing revisions a revision depends on | Simulated inventory and storage stress (extends A21 to A23, A105) |
| A119 | Workload classes are separate; STOP and playback take precedence over observation, estimation and adaptation; observation is suspendable and degradable; overload never compromises STOP or existing playback and never causes an unapproved musical fallback; unsupported combinations are not ready Stage readiness has four independent levels (§7.5.9): V1, free-running V2, adaptive V2 and a qualified combination; failing a higher level never invalidates a lower one; minimum safeguards precede experimental adaptive playback. | Simulated overload and fake workers; resource measurement is A124 |
| A120 | No creative, AI, synthesis or generation worker can enter the performance timing path; PERFORMANCE has no persistent learning, no inference and no unapproved arrangement change; disabling every creative component leaves the approved show and its timing behaviour identical | Fault-injection with fake workers (extends A28) |
| A121 | Rehearsal, timing profile, gain and timing behaviour workflows are semantic, validated and authoritative on Cue Core; no mandatory manual BPM, tap tempo or new pedal gesture exists; GO and STOP stay sufficient for linear operation; the display shows musical guidance, not raw internals | Admission and protocol tests on the simulated controller; ZenPad is V11 |
| A122 | **Hardware and musical:** the band plays rehearsals and then performances without a click track; Cue follows within the qualified bounds, degrades as authored, and the band judges the result; adaptive timing is not called supported in PERFORMANCE before this and the sub-waves of ROADMAP are complete | Dated operator-run record on the rig and PA with the exact configuration (NOT RUN) |
| A123 | **Hardware:** the rhythmic reference routing on the rehearsal rig (separate analogue send, no change to the main recording clock, Cue's return excluded, no feedback, no pass-through) and the one-feed FOH requirement are verified with actual levels, channel and latency The qualified capture and playback clock relationship (full-duplex interface, drift, capture, processing and output latency) is measured; where phase cannot be established beat-synchronised operation is not claimed (§7.5.11). | Operator-run, sound-engineer-verified record (NOT RUN) |
| A125 | A **reference-only rehearsal run** (§8.12.6, §8.12.7) is explicitly started, stopped or cancelled, never started by mode entry, song selection or signal presence; works with no learned profile, no prior and every generated layer silent; may play eligible free-running cues; retains only compact bounded observations attributed to the selected song and passage and never raw audio; a cancelled or aborted run leaves nothing; repeated runs refine one candidate; insufficient evidence yields no invented profile; no manual tempo, tap tempo or new pedal gesture | Simulated timing traces and fake adapters; real band is A122 |
| A126 | A **temporary rehearsal selection** (§8.12.9, owner decision O3) of an approved but unpublished arrangement revision is explicit, validated (integrity, compatibility), isolated from the active and previous published performance revisions, retention-protected while selected, shown as temporary with its revision identity, released explicitly or by mode change or restart, never active in PERFORMANCE, and stale commands after a mode transition are refused; an unapproved draft is never rehearsal material | Fixture revisions and the existing store and mode tests |
| A127 | **Tempo, phase and anchors** (§7.5.10, §7.5.11): a learned tempo never establishes beat phase; a GO-derived provisional anchor exists only where authored, is shown as provisional, is replaced by measured phase through bounded smooth correction, expires to the authored fallback, never causes a phase jump, catch-up playback or retroactive events, and substantial disagreement follows the authored fallback; the capture and playback clock relationship, latencies and drift are declared per qualified configuration and beat-synchronised operation is not claimed where phase cannot be established A GO-derived anchor never establishes tempo and a beat-synchronised layer needs an eligible tempo source and measured phase or an authored provisional anchor strategy. | Simulated input, anchors and clock-offset traces; real clocks are A123 |
| A128 | **Storage domains** (§11.7, ADR 0044, owner decisions D01 to D10): performance and creative storage are independent filesystems with independent capacity, reserve, thresholds, admission and reservations; a request is judged on the filesystem it lands on; creative storage is optional and its absence, substitution, failure or exhaustion never affects performance; a missing domain is unavailable, never zero percent; no combined percentage; single-SSD installations are unchanged; internal SSDs are never removable-media targets |
| A129 | **Hardware and promotion** (§11.7): provisioning (tool behaviour simulated; the appliance provisioned by the owner 2026-12-28 and partially verified), UUID mount, absent-disk safe boot and operation, permissions and trim of the secondary SSD; promotion of creative material into performance storage (planned, not implemented) |
| A124 | **Hardware:** worst-case CPU, single-core saturation, deadlines, xruns, thermal, RAM, latency and headroom with adaptive and free-running layers on Bus A and Bus B, display and controller traffic, over a prolonged soak, define the supported combinations | OptiPlex measurement record; temporary, operator-run (NOT RUN) |

### 13.3 Creative acceptance is more than software tests

A technically correct transcription or render can still be musically wrong. Evaluate with the band in context:
- Does the arrangement complement the song rather than duplicate a guitar or create a competing lead?
- Does it leave meaningful space, including silence?
- Are piano pings/lead motifs rhythmically and harmonically acceptable at actual rehearsal tempo, **and at the tempo the band actually plays on the night, without a click, including when it drifts** (I34, A122)? Does the adapted sound keep its pitch, attack and articulation, and does it stay out of the band's way when evidence is poor?
- Does the texture remain useful if the riff is repeated longer (for unmetered/loop-safe assets)?
- Is stereo placement and movement musically supportive from different positions in the room and in mono, without drawing attention away from the band?
- Are levels appropriate on separated FOH buses with external FX? Are tails and loop seams natural?
- Can the operator play their instrument and operate a cue without changing attention, remembering where they are in a complex timeline or touching the display?
- Would the band miss the contribution if it were removed, without necessarily noticing it while present?

Musical approval is an operator/band decision, not an AI score or a model confidence threshold.

## 14. Delivery roadmap and architectural gates

**The repository roadmap (`docs/ROADMAP.md`) is authoritative for milestone identifiers and sequencing; this table is the source guidance it reconciles (waves map to milestones V0–V12 there).** Spatial work spans waves 6–8: static per-layer placement with the first renders, width/movement/stereo effects with richer behaviours, spatial intent with the AI interpreter. Use small reviewable PRs and avoid one giant rewrite. Each stage must leave the legacy appliance working and testable. The names below describe proposed new work, not a claim about the repository's existing milestone numbering. The coding agent should update ADRs, requirements and acceptance maps using native repo conventions after owner signs off.

| Wave | Scope | Exit gate / dependency |
|---|---|---|
| 0 — finish v1 qualification | Close any PR #9 review/remediation, deploy approved main, execute M7A strict offline/physical baseline | Actual audible interface output, keyboard/pedal when available, cache/boot/rollback, evidence; no new stage risk |
| 1 — model and contracts | Spec/ADRs, legacy one-layer adapter, stable logical cue/layer/asset identities, manifest schema, mode/command/state simulation; transport-independent status/config contract | Existing behavior and tests pass; decide STOP/advance and profile activation; no hardware dependency |
| 2 — controller/config foundation | Bidirectional typed local protocol with fake transport, validated YAML settings/loudness measurement and revisioning, deterministic diagnostics | No raw file/shell access; mode isolation; no phone required to test |
| 3 — playback engine spike | Prove one coherent multichannel stream, physical channel profile, sample-clock alignment, two buses, failure/STOP | Actual four-output USB interface required for qualification; preserve original path until parity proven |
| 4 — composite cue playback | Finite/loop/intro-loop-release, offsets, combined headroom, authored stop policy, prepared manifest activation | A05–A14, A20/21 representative cases; no creative engine necessary; manually prepared fixtures |
| 5 — asset lifecycle + publication | Shared quota/reservation, reference protection, draft/approval/publish/rollback, import reconciliation, **setlist and song export, verification, archival and restoration with revision-aware backup evidence (§11.4)**, storage settings/API | Power-loss/fault-injection and storage stress; approved version reproducible offline; A39–A55 on fixtures and simulated media; round trip into a clean instance |
| 6 — creative input and render MVP | Bounded capture from one selected clean DI or existing asset, offline notes/onsets, one basic synth + sparse piano, basic FX, manual recipe; render and audition/publish | A15–A17/20/22; demonstrate musically distinct results on target hardware |
| 7 — richer creative behaviors | More instruments, layered recipes, note motifs, harmonic/drum/dynamic analysis, loop preparation; optionally qualified real-time creative processing | Musical approval, CPU/latency/storage budget; live creative capability remains optional |
| 8 — local AI interpreter | Constrained intent → validated recipe/diff with manual fallback, local runtime benchmark, license/model artifacts, diagnostics explanation outside performance | A18/28; test prompt corpus, disable model and perform identical show |
| P — dedicated smartphone (parallel once hardware available) | USB power/data transport + native dedicated UI using tested contracts; ZenPad kiosk, boot and cable qualification | A23–A27, A30/31. Can prototype app/transport simulator before device; physical guarantee cannot be made without phone |
| F — integrated rehearsal/production | Complete hardware rig, real controller assignments and FOH buses; repeatable end-to-end creative and performance workflow | A30–A32 and all relevant inherited requirements pass; owner approves supported configuration |

Dependencies: Wave 1 decisions precede schema changes. Wave 4 needs proven backend path; Wave 5 should be designed early and implemented before retaining creative assets, and its export, archival and restoration capability is part of that milestone, not a later addition: the appliance must not begin accumulating substantial durable creative material (waves 6–8) before the operator can preserve and reclaim it; Waves 6–8 depend on initial storage guard; phone UI can advance against fake/local protocol without hardware but cannot be qualified until the real management device (ZenPad) and cable. Creative and AI work is not a prerequisite for composite playback. Do not order a major backend rewrite before the actual interface spike.

**Placement of the adaptive-timing, rehearsal and layer-gain refinements (2026-12-27), reconciled with ROADMAP.** In summary (the authoritative table and acceptance-row ownership are in [ROADMAP](../ROADMAP.md)): **V1 and V2** already own the mode mechanism and the admission matrix, extended by the REHEARSAL mode (A107) as a simulation; **V4.3** stays independently deliverable (owner decision O5): it may add reserved timing capability fixtures and the explicit handling of unknown capability data (§11.6, A117 first part) and needs no clock, estimator, live capture, adaptive playback or unrelated Proposed ADR, while real timing profile storage is the sub-wave V4T after a reviewed persistence format decision; **V5** (with its timing extension V5T) refines the composite scheduler with a shared musical clock abstraction, musically relative scheduling, deterministic simulated timing input, adaptive and non-adaptive layers, coupled layer timing and authored fallback, developable with simulated timing evidence and requiring neither physical audio input nor creative generation (A108 to A112, A114, A116, A119); **V6** keeps its scope (physical multichannel playback) and the *timing sub-waves V6T0 to V6T5* (minimum resource safeguards, physical reference capture, offline then live estimation, fixture then real tracking, offline then simulated then experimental adaptive playback, complete workload qualification) are separated into software-only experiments, fixture-based integration, appliance experiments and real band qualification, each depending on a named deliverable and not on a parent wave's completion; **V7** lets creative arrangements carry timing-sensitive layer intent, recommendations, source observations, editable and approved timing behaviour and per-layer gain (A111, A115), preserving the independent development of V5 and V7 and the purpose of IC1; **V11** extends the ZenPad workflows (A121); **V12** extends integrated qualification to bands performing without a click (A122 to A124). Adaptive timing may be called *supported in PERFORMANCE* only after the owner-approved gate of ROADMAP (O7: applicable ADRs Accepted, V6T0 to V6T5 complete, real hardware and workload combinations qualified, STOP protected under load, the band qualification V12T and the owner's approval of the supported configuration); a configuration without timing-sensitive layers is unaffected and can be qualified without them.

**Placement of the instrument, layer, musical-context and synthesis refinements (2026-12-25), reconciled with ROADMAP.** The authoritative row-by-row ownership (acceptance rows A56 to A99) is the table in [ROADMAP](../ROADMAP.md); in summary: V1 keeps layer and asset identity compatible with stable musical-layer identity (data model only). V2 owns the operation admission matrix (§10.4) as a protocol contract. V4 owns storage, retention and protection for instruments, synthesis assets and independently retained stems, and the backup and restore contract for layer structures (A68). V7 introduces the foundational creative workflow: capture and analysis, manual musical context with explicit-over-inferred precedence, basic generation, independent layer identity and rendering, and foundational selective regeneration. V8 establishes the curated instrument and synthesis palette: sampled instruments, the one qualified synthesis engine with static synthesis profiles (intrinsic modulation and timbral evolution only), the unified catalogue and layer model, practical layer refinement, static stereo positioning and the provisioning and asset-lifecycle contracts; V8 does not depend on programmable evolution. V9 adds programmable parameter automation, bounded movement and modulation over time, advanced stereo processing, loop-seam and release continuity and extended expression and harmonic strategies. V10 adds optional AI interpretation: natural-language intent, validated synthesis profile selection, musical-context interpretation and selective AI-assisted layer refinement. V11 exposes the established creative and management contracts on the ZenPad (§10.4). V12 validates the musical and operational outcome with the band on the rehearsal rig, including an actual multi-cue rehearsal session, the approval and publication of its result and the deterministic playback of the resulting cues. Creative sessions and review are placed as follows (ownership per row in ROADMAP): V1 keeps song, cue and asset identity compatible with stable session, cue-slot, capture and take identities (no capture or rendering); V2 owns the semantic session, capture and audition command contracts against simulated controllers; V4 owns retention, admission, recovery and backup contracts for session material and reviewable assets; V5 owns simulated preview of authored cue behaviour; V7 owns planned and exploratory sessions, multiple takes, explicit capture progression, immediate and deferred policies, bounded jobs, persistent review and basic audition of retained material; V8 and V9 extend sessions with qualified instruments, synthesis profiles and spatial audition; V10 adds optional intent interpretation at song, cue and layer level; V11 provides the session preparation, capture and review experience on the ZenPad. The foundational creative workflow (V7, V8) never depends on AI (V10) or advanced stereo processing and programmable evolution (V9). Selection of any engine follows §8.9 and waits for no contract work. The first V2 implementation PR (V1) does not include an instrument library, renderer or creative UI.

Scope intentionally deferred: fully autonomous performance recognition/triggering, real-time AI composition at concerts, live adaptation against input in PERFORMANCE *(exception accepted by ADR 0038: only the bounded rhythmic reference adaptation of §7.5; the deferral stands for everything beyond it)*, cross-cue overlapping GO, mandatory click/tempo maps *(the owner direction of 2026-12-27 confirms: no click and no manual BPM are required)*, cloud/network control, arbitrary plugin marketplace, DAW-style editing, native GPU requirement, external effects MIDI automation. Each would need a separate decision and must not be introduced incidentally.

## 15. Decision register

### 15.1 Settled product direction from the conversation

| Decision | Direction |
|---|---|
| D01 | Offline appliance; no network dependence. Audio and foot controller USB. Smartphone wired sole-purpose control interface; AOA/serial selection to test. |
| D02 | USB root-only, filenames determine sequence, simple USB-only remains available. |
| D03 | Rehearsal is creative production/approval; live consumes already generated and approved material. |
| D04 | Smartphone supports creation, operational feedback, settings and storage. Foot pedal starts/stops creative operation, and performs simple logical GO/STOP live. |
| D05 | AI interprets natural-language intended atmosphere into requirements/recipes; multiple possible instruments/effects, not only drones. |
| D06 | Song has multiple cues, arbitrary musical gaps, not forced whole-song timeline. |
| D07 | Imported and generated tracks may play simultaneously with separately routable stereo buses, external FX optional. |
| D08 | Attenuation-only normalization option; no destructive amplification. |
| D09 | Automatic storage bounds on small SSD; protect approved material. |
| D10 | Cue complements band, does not become focus; configuration and complexity are built into preparation/appliance. |
| D12 | Cue must not be the sole holder of the band's material: a published setlist or selected songs can be saved to a separate writable USB device from MANAGEMENT, verified, restored later and, deliberately, archived locally (§11.4). The root-only import stick stays read-only and unchanged. Export is a portable representation of the authored performance, never a recording of the output. |
| D13 | Sampled acoustic instruments are first-class creative sources next to synthesisers; the initial library is free and legitimately licensed only; trumpet is a core requirement (§8.5). SFZ and sfizz are preferred candidates to investigate, not decisions. |
| D14 | Creative arrangements are non-destructively editable layer by layer, with selective regeneration that reuses unchanged stem bytes, locking, and approved or published arrangements immutable (§8.6). |
| D16 | Advanced synthesis is first-class beside sampled instruments, through an engine-independent profile registry, one qualified engine preferred (Surge XT primary candidate; Yoshimi and Cardinal alternatives), no engine committed before qualification (§8.8). |
| D17 | Rehearsal capture is organised in creative sessions: planned cue slots or exploratory passages, captured with GO and STOP and no screen interaction between passages, rendered immediately or deferred, with capture order independent of final cue order (§8.10). |
| D18 | Retained material can be reviewed and auditioned later, independently of the band, input sources, import stick, AI and engines, and listening never changes, approves or publishes anything (§8.11). |
| D19 | Provisional song drafts are created, named and developed in CREATIVE; publication, setlists and activation stay in MANAGEMENT and are never implied (OD-01, ADR 0034). |
| D20 | Authored creative preview is integrated at checkpoint IC1 from the V5 scheduling contract and V7 creative arrangements, developed independently and completed before V12 (OD-02, §8.11.9). |
| D21 | STOP acts on the foreground operation only; background and pending generation are cancelled by explicit management-device commands (OD-03, §8.10.8). |
| D22 | Explicit stereo audition is available in CREATIVE without changing published routing or performance builds (OD-04, §8.11.8). |
| D15 | Detected pitch is not harmony: Cue never imposes a scale it cannot justify, and operator intent outranks inference (§8.7). |
| D11 | Stereo is a creative dimension: layers have independent placement, width, bounded movement and spatial effects, all rendered in rehearsal; imported Bus A material keeps its original image (§7.4). Centred, narrow and static sounds stay valid. |
| D23 | *(Owner direction 2026-12-27.)* BRØNN does not perform against a click. Cue follows the band: no click track and no manual BPM in ordinary operation; it estimates tempo and pulse from suitable audio input as early as practical, adapts approved tempo-sensitive material as the band plays, and benefits from repeated rehearsals. Performance reliability outranks sophistication of adaptation (§7.5). |
| D24 | *(Owner direction 2026-12-27.)* Learning never silently rewrites approved creative material; rehearsal observations improve candidate timing profiles that the operator reviews, trials, approves and can roll back; approved profiles and published content are immutable (§8.12). |
| D25 | *(Owner direction 2026-12-27.)* Not all layers follow musical timing: each layer is free-running, pulse-following or beat-synchronised as its musical role requires, recommended by Cue and overridable by the operator (§7.5.7). |
| D26 | *(Owner direction 2026-12-27.)* Gain is adjustable independently per layer, distinct from attenuation-only normalisation and from temporary audition levels (§7.6). |
| D27 | *(Owner direction 2026-12-27.)* The operator never needs complex foot-pedal combinations, manual BPM entry or tap tempo; REHEARSAL is a distinct mode and not a creative-generation mode (§4.2). The contracts that realise D23 to D27 are Accepted (ADR 0038 to 0041, owner, 2026-12-27); their mechanisms are undecided (I28 to I37) and their limits are set by measurement. |

### 15.2 Proposed decisions needing confirmation / qualification (P21 to P24 Accepted on 2026-12-27)

| ID | Recommendation | Consequence / alternative |
|---|---|---|
| P01 | STOP on a prepared operator-ended cue completes it and arms next; finite early STOP re-arms. Existing raw USB semantics unchanged. **Accepted 2026-12-20: option A** (ADR 0018). | Keeps loop exit a single press. All-STOP-re-arm alternative requires NEXT for sustained cue and extra live action. Confirm before coding behavior. |
| P02 | Default GO during PLAYING/STOPPING ignored; no cross-cue overlap initially. | Simpler fault containment; later explicit transition contract if musical need. |
| P03 | Three pedal preferred GO/STOP/PREVIOUS, NEXT/RESET on touchscreen or extra HID keys; actual assignment after rehearsal trial. | Fewer physical controls than logical operations. Need verify sufficient navigation without screen for intended use; consider four/five pedal hardware if necessary, no mandatory combinations. |
| P04 | Explicit USB-only vs prepared show profile, persists last selection; no automatic USB substitution of published show. | Prevents accidental concert set replacement; simple USB remains default for existing installation. |
| P05 | Target logical 48 kHz, four-channel interface profile; one shared clock and backend; final hardware/model not selected. | Two-output interface retained for USB-only. Must prove physical mapping/latency. |
| P06 | First capture path clean mono DI, offline capture-first + synth/piano before optional live experimentation. | Lower risk, supports immediate foot workflow and rendered show; measured live capability may come later. |
| P07 | Example loudness -18 LUFS, -2 dBTP attenuation only; disabled for existing installs until configured. | Band/FOH approves values, policy pinned in published version. |
| P08 | Working/durable/model quotas and capture limits in §11, actual available capacity verified; no protected eviction. | Refuse new work rather than lose approved show; adjust after measurements. |
| P09 | CPU-first small local text model and lightweight audio analysis; GPU optional benchmark. | No AI dependency in playback; exact model/runtime/license deliberately unchosen. |
| P10 | Management device (ZenPad) dedicated mode, AOA or alternative wired transport, 2–10 m power/data; no promise of automatic wake from depleted battery until proven. | Need real device; possibly require a simple explicit phone startup or alternate hardware if lifecycle fails. |
| P11 | Keep original asset bytes and content-address identity; migration/storage implementation to be decided after repo inspection, export to separate confirmed USB. | Prevents cache cleanup or USB renaming from breaking published show. |
| P13 | Spatial parameters, panning law, stereo processing and rendering algorithms, movement and mono-compatibility bounds are chosen after investigations I08–I11; recommended: static per-layer placement first, movement and stereo effects later (V8 then V9). | Avoids committing to an effect framework early; mono-compatible default width bounds must be measured. |
| P14 | Setlist export, archival and restoration as one coherent capability with two profiles (Full project backup, recommended; Performance backup), transactional export with verification, revision-aware backup evidence, explicit archival that never weakens published-revision protection, and silent, explicit, non-overwriting restore (§11.4). Mechanism-level choices (archive container, serialization, chunking, where evidence lives) are deliberately not made. | ADR 0031 (Proposed). Alternative: a file copy without receipts or verification (rejected: cannot prove a backup is valid or current). |
| P15 | Sampled instruments as first-class managed factory assets: engine-independent capability catalogue, free-only library, explicit offline provisioning, separate storage budget (target 5–8 GiB, ceiling 10 GiB, models separate), instruments never evicted automatically and never required to play approved audio (§8.5, §11.1). | ADR 0033 (Proposed). Sampler, format and library list not chosen (I18, I19, I20). Alternative: synthesis only (rejected by the owner's quality requirement). |
| P16 | Non-destructive layer editing with stable layer identity, locking and selective regeneration by stem-byte reuse; refused in PERFORMANCE (§8.6). | ADR 0024 (extended, Proposed), ADR 0020, ADR 0031. Mechanism deferred (I21). |
| P17 | Musical context kept separate from detection: observations, interpretation, intent and generation; optional song-level profile with inheritance and override; bounded harmonic strategies (§8.7). | ADR 0024 (extended, Proposed), ADR 0027. Analysis method not chosen (I06, I22). |
| P18 | Advanced synthesis and the atmospheric palette: engine-independent synthesis profile registry, bounded sound evolution with musical restraint, one unified layer model with a reproducibility record, managed synthesis assets (about 1 GiB, no runtime download) (§8.8). | ADR 0033 (extended, Proposed), ADR 0024, ADR 0027. Engine not chosen (I23, I24, I25). Alternative: several partially integrated engines (rejected by the owner: prefer one versatile engine). |
| P19 | Creative sessions, cue slots, planned and exploratory capture, deferred rendering as the proposed multi-cue default, bounded contextual job control (OD-03) and recovery without automatic resumption (§8.10). Provisional song drafts in CREATIVE (OD-01, §8.10.13). | ADR 0024, 0020, 0023, 0025, 0027 and 0031 (refined, Proposed); ADR 0034 (Accepted, clarifies ADR 0017; C20 resolved). Alternative: one configured job per cue (rejected: it does not fit rehearsal). |
| P20 | Persistent review and independent audition of retained material as a CREATIVE operation, with authored multichannel and explicit stereo audition routes (OD-04, §8.11.8) and an integration checkpoint for authored preview (OD-02, §8.11.9). | ADR 0024 and 0023 (refined, Proposed); ADR 0019 scheduling reused; IC1 in ROADMAP. |
| P21 | REHEARSAL as a fourth mode on the existing mode mechanism, not a creative-generation mode; learning only there; PERFORMANCE persists nothing about timing (§4.2). | ADR 0039 (Accepted, owner, 2026-12-27; contract only). Alternatives: a flag inside PERFORMANCE (weak guarantee); rehearsal inside CREATIVE (admits generation and editing). |
| P22 | A deliberate, limited exception to the performance boundary: bounded rhythmic reference observation, one shared musical clock, bounded adaptation of approved timing-sensitive layers, deterministic authored fallback, volatile state (§7.5). | ADR 0038 (Accepted, owner, 2026-12-27; contract only). Alternative: keep the prohibition total (the fallback; free-running material only). Conflicts with the current §1.2 item 4, §6.4, SP-11. |
| P23 | Learned timing profiles kept separate from musical material and live state; progressive, conservative learning in REHEARSAL; operator approval; approved revisions immutable and pinned by new immutable performance revisions without copying assets; retention and backup meaning (§8.12, §11.6). | ADR 0040 (Accepted, owner, 2026-12-27; contract only). Alternatives: learn into the approved arrangement (rejected); store raw recordings (rejected by default). Schema is a separate later decision. |
| P24 | Three per-layer timing behaviour classes with authored degradation, adaptive playback as an approved operation on immutable stems, and per-layer authored gain distinct from normalisation (§7.5.7, §7.5.8, §7.6). | ADR 0041 (Accepted, owner, 2026-12-27; contract only). Alternative: timing class per instrument type (rejected). |
| P12 | Technical quality targets, job bounds, release max and stop metrics in §§6/8/11/13 are provisional. | Benchmarks on actual OptiPlex, physical devices and band audition decide acceptance thresholds. |

### 15.3 Open implementation questions

- Exact CPU variant, available disk space, thermal behavior and integrated GPU capability of target unit; do not assume modern acceleration.
- Which replacement USB audio interface will be used at rehearsal and concert? Can it independently route four physical outputs under Linux? Which inputs are available/qualified, sample rates and direct-monitor setup?
- ZenPad battery condition, kiosk provisioning, host accessory permission/boot behavior, active cable and charging solution at 10 m.
- Exact three-pedal device and whether GO, STOP and both directions can be comfortably supported with available controls.
- Timing tolerance of generated melodic elements without a click. Are specific songs suitable for short phrases versus free-running textures?
- The operator's preferred backup rhythm (for example export at the end of each rehearsal). The product shows backup freshness (§11.4.5) but imposes no schedule.
- Archive container: working direction (not yet a decision) is a directory named like `BRONN_Winter_2026_v004.cuebackup/` holding a JSON manifest, content-addressed asset files (one file per asset, so no FAT32 4 GiB limit and identical bytes stored once) and a completion marker written last, using only standard-library JSON and SHA-256. Investigation I17 confirms or rejects it. The name is illustrative.
- **Decided (owner, 2026-12-20; recorded in ADR 0031):** receipts are small appliance-side files written with the ADR 0006 stage-and-rename pattern (the I15 store may absorb them later), keeping the latest verified receipt per revision and profile plus the five most recent failed attempts, and a copy sits in the archive manifest; the archive carries an integer format version, every release restores all earlier versions and a newer version is refused with an "update Cue" message; restore offers exactly **restore as a copy** and **skip** in the first release (a "new revision of the existing song" option is deferred); archival and deletion do not require a verified export but need the doubled confirmation of §11.4.6; raw input captures need not be retained.
- What is the minimum acceptable creative palette for BRØNN's first working demo? Proposed: sparse piano, dark/warm evolving synth, optional combination; clean input from one guitar.
- Which spatial defaults and bounds (width, movement depth/rate, mono-sum loss) suit the band, and is a mono FOH or mono external FX chain ever in use?
- Session limits (capture duration, captures per session, session storage, pending jobs, job duration, retained alternatives) and the sequencing of a batch session are proposals until measured (I26, I27).
- **Owner decisions OD-V5T-1 to OD-V5T-7 of 2026-12-29 (PR 42 review), recorded as approved** (§7.5.12a): optional-layer fallback coverage, no retrospective events, beat re-entry only at authored future entries, fixed-duration adaptive loops refused, one shared anchor with per-layer authorisation, tracker must supply musical-position evidence, optional-layer failure isolation (requirement accepted; implementation deferred to the executor wave).
- **Owner decisions of 2026-12-27 (PR 29 review), recorded as approved.** Approval records the direction and the requirement; it is **not** acceptance of an ADR, a mechanism or a number, and it authorises no implementation by itself. **O1** bounded rhythmic reference analysis, musical clock tracking and approved tempo adaptation of existing musical material are permitted in PERFORMANCE as a narrow exception (no generative AI, composition, instrument rendering or generation, persistent learning, profile modification, unbounded analysis or unqualified combinations; graceful degradation that never compromises playback and STOP) (ADR 0038). **O2** REHEARSAL is a distinct mode between CREATIVE and PERFORMANCE, neither another creative mode nor an unrestricted PERFORMANCE (ADR 0039). **O3** an approved but unpublished arrangement may be temporarily and explicitly selected for rehearsal, validated and isolated from the performance configuration (§8.12.9, ADR 0039). **O4** the operator may review, test and explicitly approve a candidate profile in an appropriate CREATIVE or REHEARSAL workflow while playback is stopped; approval never modifies a published revision (§8.12.4, ADR 0040). **O5** the logical persistence, backup, restoration, compatibility and retention contracts are resolved (§11.6, ADR 0040); V4.3 does not depend on the adaptive timing architecture; reserved capability fixtures are allowed; a concrete timing persistence format is decided and reviewed before any timing data is persisted. **O6** per-layer gain is attenuation-only (§7.6, ADR 0041). **O7** adaptive timing is supported in PERFORMANCE only after the applicable decisions are Accepted, the timing waves are complete, real hardware is qualified, representative workload combinations are measured, STOP and playback stay protected under load, integrated rehearsal with the band is qualified and the owner approves the supported configuration; automated tests alone never suffice (§14, ROADMAP). **O8** Cue never invents a tempo; an opening uses an approved prior, an explicitly authored provisional GO anchor or another approved fallback, otherwise timing-sensitive playback is withheld or degraded as authored (§7.5.5, §7.5.10).
- **ADR 0038 to 0041 Accepted (owner, 2026-12-27), in the order 0039, 0038, 0040, 0041.** Acceptance records approved architectural contracts. It does not mean that any capability is implemented, qualified, deployed or authorised for stage use. **Remaining independent decisions, none made here:** ADR 0019 (scheduling), ADR 0024 (creative arrangement) and ADR 0025 (workload isolation) stay Proposed and are implementation prerequisites or consistency notes of the timing waves; the persisted timing format (required by V4T only, never by V4.3); the technology ADRs for the estimator, tracker, stretcher and stem representation (after I28 to I33); the supported reference channel, feed and interface (I36); every numerical bound, by measurement.
- **Open technical questions of the 2026-12-27 refinement (investigations I28 to I37):** how reliably a mono kick, kick and snare or drum submix yields pulse and tempo, and half-time and double-time handling, at slow tempos and with sparse or irregular playing (I28); how much an approved opening prior from earlier rehearsals can replace live evidence (I29); how many rehearsals make a candidate profile trustworthy and how to weight a bad rehearsal (I30); how much bounded tracking can follow without audible artefacts (I31); which stem representation and time-stretching candidates preserve pitch, stereo and articulation (I32); how adaptive and free-running layers share one scheduler (I33); whether piano, trumpet, strings, synthesisers and rhythmic atmospheres stay musical across the band's tempo range (I34); the worst-case resource cost on the OptiPlex (I35); the actual routing, level and latency of the reference at the rig and FOH (I36); and recovery from reference loss, false onsets and clipping (I37). Timing tolerance of generated melodic elements without a click, formerly an open question, is now these investigations.
- **Resolved owner questions (provenance):** the former questions *whether ADR 0017 is clarified for provisional song drafts* (C20) and *whether authored preview may precede V12 without a new milestone dependency* were closed by owner decisions OD-01 and OD-02 of 2026-12-25 (§8.10.13, ADR 0034, §8.11.9, ROADMAP IC1). F06 (STOP) and F07 (stereo-only audition) were closed by OD-03 and OD-04.
- Can one engine (Surge XT's native engine or surgepy first) serve every atmospheric category headlessly, deterministically and within OptiPlex limits, and under which licence can its factory presets, wavetables and rendered audio be provisioned and used (I23, I24)? How much musical restraint can be enforced by profile bounds alone (I25)?
- Which free instruments actually qualify (loading, articulation, resources, licence, sound), and which sampler renders them acceptably on the OptiPlex (I18 to I20)? Is a felt piano, a harmonium or a flugelhorn available under a free licence?
- Which mechanism realises stem reuse and prepared playback of layered cues (separate stems or a prepared mix) without weakening the playback contract (I21)?
- How much harmonic evidence is enough to report a tonal centre from a clean DI of low-tuned, distorted guitar, and how is it displayed on a small screen without implying certainty (I22)?
- Does the owner want one common STOP termination policy for all authored cues, or explicit policy by cue type as recommended?

### 15.4 ADR dependency classes and the corrected acceptance order (adaptive timing)

Four different kinds of relationship exist between decisions and they are never mixed: **(1) normative acceptance dependencies** (an ADR cannot be Accepted before the ADRs its contract rests on; the `Depends on:` line of each ADR, and nothing else); **(2) implementation dependencies** (what must exist before the behaviour is built, for example a scheduler); **(3) hardware integration prerequisites** (a qualified input or interface); **(4) qualification prerequisites** (measurements and listening). Shared terminology, mutual references and implementation integration are **not** normative acceptance dependencies. The normative graph is **acyclic** (checked by `tests/v2_governance.py`).

| ADR | Normative acceptance dependencies | Status of those | Implementation prerequisites (not acceptance dependencies) |
|---|---|---|---|
| 0039 REHEARSAL mode | 0016 | Accepted | V5 simulated rehearsal; ADR 0019 (Proposed) for the scheduler |
| 0038 Reference and musical clock | 0016, 0018 | Accepted | ADR 0019, ADR 0025 (both still Proposed, not accepted by this change); V6T0 safeguards; I36 |
| 0041 Layer timing and gain | 0018, 0022, 0038 | All Accepted (0038 first) | ADR 0019, ADR 0024 (Proposed); I32, I33 |
| 0040 Timing profiles | 0017, 0020, 0031, 0036, 0037 | All Accepted | The persisted timing format decision, required by **V4T** (never by V4.3) before any timing profile data is stored; V6T3b (and V4T for persistence) |

Acceptance order (done, 2026-12-27): 0039, 0038 and 0040 are independent of each other; 0041 follows 0038. **ADR 0040 does not gate V4.3 and V4.3 does not gate on any of the four** (ROADMAP "V4.3 independence"). Previously 0038 and 0041 required each other and 0038 required ADR 0019 and ADR 0025, and 0040 required 0038 and 0039; those edges were removed or reclassified in the PR 29 remediation.

## 16. Definition of done for the expanded appliance

A usable release is not defined by having an AI model, a beautiful screen or a long list of instruments. It is defined by the following demonstrated workflow:

1. A band member brings the compact appliance to rehearsal, connects power, USB interface, USB pedal and dedicated wired controller. Connects separate sample/atmosphere outputs and isolated selected source input as required.
2. It boots silently offline and restores the selected valid set; a basic USB stick can be used without a phone.
3. In CREATIVE, choose a passage, specify a desired complementary sound with manual controls or local AI, and start/stop the capture or qualified generation via pedal while playing. Produce and audition piano, synth or another distinct texture, individually or together.
4. Create an arrangement combining an existing USB sample and one or more generated layers, with a loop or prepared release where helpful. Approve and publish it, without changing the original USB sample.
5. Return to PERFORMANCE without leaving creative tasks active. One pedal GO plays the composite material through two separately controllable stereo outputs, aligned to the prepared event. STOP ends it correctly; gap lengths and subsequent GO are controlled by the musician, not a song-length track. A rehearsal repeat is easy.
6. Reboot without internet or original USB; the selected approved show remains available and silent until GO. Unplug the phone during a performance test; pedal playback and STOP remain functional. Disable AI and play the same approved show.
7. Inspect storage and config on the dedicated controller. Routine abandoned take and cache cleanup occurs automatically within policy; approved show cannot be deleted by cleanup. Demonstrate, from the dedicated display only, saving the setlist to a backup USB with verified success, restoring it (and a single song) into a clean or another instance without AI, rendering or a network, archiving an obsolete song with an honest reclaimable figure, rollback and disk pressure behavior.
8. All relevant automated, hardware and musician acceptance criteria pass on the exact qualified configuration, and outstanding limits are documented.

Only then call the supported configuration stage-ready. Optional future sounds and richer interpretations can grow without changing the live pedal contract.

---

### Owner review and adoption

This document is stored at `docs/specs/creative-performance-appliance.md`. Existing ADRs are not replaced; conflicts are listed in [reconciliation.md](reconciliation.md) and each needs an owner decision recorded as an ADR (proposals are in `docs/adr/`, status Proposed, and the register is `docs/V2-DECISIONS.md`). No implementation, deployment or hardware test is part of establishing this document.

The decisions that need earliest resolution are P01 (normal STOP/advance semantics), P04 (prepared show vs USB activation), P05 (output routing/engine), P08 (storage/published asset protection) and, for spatial work, P13. The rest can evolve behind stable interfaces.

**Design test:** The preparation workflow may take time. The concert workflow must remain as simple as stepping on a pedal, and Cue should be just as useful when the best thing it can contribute is silence.
