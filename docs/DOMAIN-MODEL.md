# V2 domain model and operational contracts (milestone V1 foundations)

Status: **implemented as logical contracts and simulation; not a runtime capability.** Governing ADRs (all Accepted): [0016](adr/0016-appliance-state-and-mode-contract.md), [0017](adr/0017-domain-model-and-activation-profiles.md), [0018](adr/0018-cue-termination-and-advancement-semantics.md), [0034](adr/0034-provisional-song-drafts-in-creative-mode.md). Roadmap: [V1](ROADMAP.md). Specification: [§5](specs/creative-performance-appliance.md).

Implemented domain contracts do **not** mean implemented creative functionality, persistent prepared shows, physical composite playback, operational readiness or concert readiness. The deployed appliance is the unchanged USB-only product.

## Where things live

| Module | Responsibility | In the deployed path? |
|---|---|---|
| `cue/modes.py` | `Mode`, `ModeState` (identity, central admission, control epoch, idle-only transitions, quiescence). Pure. | **Yes, minimally:** `CueApp` owns one `ModeState`; only PERFORMANCE is enabled |
| `cue/domain/model.py` | Immutable `Library`, `Song`, `Draft`, `SongRevision`, `Cue`, `Layer`, `Asset`, `Setlist`, `Build`; the single invariant checker `Library.validate()` | No |
| `cue/domain/manifest.py` | Versioned logical manifest (`load_manifest`, `dump_manifest`), all violations reported | No |
| `cue/domain/legacy.py` | Adapter: a `cue.setlist.Discovery` as one-cue songs | No |
| `cue/domain/profiles.py` | USB-only and prepared-show contract functions, NOT READY readiness, reconciliation outcomes | No |
| `cue/domain/prepared.py` | **Simulated** ADR 0018 state contract for prepared cues | No |

`tests/test_v1_isolation.py` proves that no runtime module imports `cue.domain`, that `cue.domain` uses only the standard library and the `State` enum, that only `app.py` uses `cue.modes`, and that the playback, ordering, HID, import, cache and configuration modules do not know the new concepts. `CueApp` stays the single operational authority and `CueEngine` the single deployed cue state machine; `PreparedCueEngine` is a reviewable contract model, proved identical to `CueEngine` for legacy cues by an exhaustive differential test and never wired in.

## Identities and revisions

| Concept | Identity | Not the identity |
|---|---|---|
| Song, cue, layer, setlist, asset | stable string id (`ID_PATTERN`) | label, filename, position in a song or setlist |
| Song revision | `revision_id`, unique per song; cues/layers keep their ids across revisions | the revision order |
| Asset content | `ContentDigest(algorithm, value)`; an asset id is immutable content (re-registering other bytes under the same id is `ASSET_MISMATCH`) | the filename: the same name with different bytes is a different asset; identical bytes may back several layers, cues and songs |
| Build | activation-time `build_id` supplied by the activator; resolution is deterministic | the content (two builds of the same inputs differ only by `build_id`) |

Renaming a song or reordering a setlist changes no identity. Editing a draft never alters a published revision. Resolving a build copies nothing mutable: later publication or setlist edits cannot change it. A cue/layer id belongs to one song for the whole library (it may recur across that song's revisions).

**Draft versus published (ADR 0034).** A provisional draft is a `Song` with no revisions, optionally no label, and a `Draft` with zero cues. `create_draft`, `rename_song` and `edit_draft` never publish, add to a setlist or build. A setlist may only reference a song with a published revision (`UNPUBLISHED_SONG_IN_SETLIST`). `publish_draft` is an in-memory operation, not the transactional publication of ADR 0020.

**Cue kinds** (`Termination`): `legacy` (exactly one finite layer, Bus A), `finite` (prepared, no indefinite layer) and `operator_ended` (prepared, at least one indefinite layer). Layers carry only identity, asset reference, logical bus name and `finite`/`indefinite` extent: scheduling, offsets, loops and routing detail belong to ADR 0019.

## Manifest (logical, provisional)

`schema_version` 1 with `assets`, `songs` (published revisions and optional draft), `setlists`, `builds`. Ordering is explicit `position` 1..n. Violation codes: `UNSUPPORTED_SCHEMA`, `MALFORMED`, `MISSING_ID`, `INVALID_ID`, `DUPLICATE_ID`, `DANGLING_ASSET`, `DANGLING_SONG`, `DANGLING_REVISION`, `INCONSISTENT_REVISION`, `BAD_ORDER`, `BAD_TERMINATION`, `BAD_DIGEST`, `MISSING_LABEL`, `UNPUBLISHED_SONG_IN_SETLIST`. Unknown keys are refused. Loading builds new objects and returns all of them or raises with every violation; the input and any earlier state are untouched. It carries no paths, device ids, transport or backend. **The dict form is a test fixture representation. No storage format, identifier scheme or digest algorithm is chosen**: `sha256` is the algorithm the cache already uses, and the legacy id scheme (digest plus occurrence) is a replaceable fixture choice; both need the ADR process before becoming a compatibility surface.

## Legacy USB adapter

`legacy_library(discovery, digest_of)` consumes the order of `cue.setlist.discover` and never sorts. Each cue becomes one song, one cue, one layer (Bus A) and one asset labelled with the filename; identical bytes under two names share one asset and stay two songs. Tests run the real discovery over temporary directories (numeric prefixes of every width, mixed, casing, Unicode, subdirectories, hidden and unsupported files) and compare with the discovered order, content digests and the sequence `CueApp` arms. The stick is only read.

## Profiles and reconciliation

`import_disposition`: USB-only activates when idle and defers while playing (never audio); prepared show only stages. `apply_staged`: prepared show only, idle only. `selected_build_readiness`: an absent, empty, incomplete or corrupt selected build is NOT READY with a reason, and no other show is substituted. `reconcile`: outcomes `unchanged`, `renamed` (digest match), `replaced` (same label, different bytes: a proposal, never an association), `added`, `removed`, `ambiguous` (duplicate digests); only an unchanged stick needs no explicit resolution. None of this stages, persists or activates anything, and the deployed appliance has no profile selector.

## Modes (ADR 0016)

Every start is PERFORMANCE at epoch 0 (the constructor cannot start elsewhere, so boot, recovery and reconnection cannot resume another mode). `request(target, audio_active, quiesce_creative)` refuses: a mode that is not enabled (`MODE_NOT_ENABLED`), the current mode, active or unknown audio (`AUDIO_ACTIVE`), and entry to PERFORMANCE unless creative work is attested joined (`CANNOT_QUIESCE`, including a raising hook). `admit(command, edge_epoch)` rejects any command whose physical edge belongs to another epoch (`STALE_EPOCH`, which is how a pedal held across a transition is fenced) and commands the mode does not admit. `CueApp.request_mode` refuses CREATIVE and MANAGEMENT today; `CueApp.execute(command, epoch=None)` behaves exactly as before for a current or omitted epoch. HID mappings and adapters are unchanged and pass no epoch yet. No worker, IPC, service or process exists for any future mode.

## Prepared-cue contract (ADR 0018), simulated

`PreparedCueEngine` is driven by commands and events (`started`, `ended`, `stopped`, `released`, `error`) and returns intents (`play`, `stop`, `release`, `abort`). Finite: natural end arms the next cue silently; early STOP re-arms the same one. Operator-ended: STOP requests the authored release and the next cue is armed only on `released`; it never ends naturally. A second STOP while STOPPING of a prepared cue aborts and re-arms the interrupted cue at once and invalidates its instance. Errors (start, runtime, release) never advance. Legacy cues keep the legacy rules, including STOP ignored while STOPPING. Delayed, duplicate and stale-generation events are ignored. Release is simulated by an event: there is no fade, scheduler or audio.

## Remaining V1 boundaries and decisions to raise

- No persistence, store, publication transaction, activation, rollback or prepared-show selector (V4, ADR 0020 Proposed).
- No scheduling, loops, offsets, routing or multi-layer audio (V5, ADR 0019 Proposed).
- No creative session, capture, take, recipe, candidate or instrument entity: identities and revisions are compatible, nothing speculative exists (V7 and later).
- CREATIVE and MANAGEMENT admission tables are empty for performance commands; their operation sets arrive with V2/V7 (spec §10.4).
- Open for the owner, not decided here: the durable identifier scheme, digest algorithm and manifest serialisation (ADR 0017 "not decided"); whether a song may appear twice in one setlist (V1 refuses it as ambiguous ordering); whether `OPERATOR_ENDED`'s release bound is a cue field (ADR 0019); how the one deployed engine will eventually absorb the prepared contract (V5).
