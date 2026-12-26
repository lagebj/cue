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

Renaming a song or reordering a setlist changes no identity. A setlist is an ordered list of references, so the same song may be referenced more than once (ADR 0017 does not forbid it; no owner decision is needed): each reference has its own position, the song and its assets exist once, a build pins one revision per song, and each occurrence is a separate cue instance in the simulated sequence. An occurrence has no identifier beyond its position; a persistent occurrence identity would be a later decision. Editing a draft never alters a published revision. Resolving a build copies nothing mutable: later publication or setlist edits cannot change it. A cue/layer id belongs to one song for the whole library (it may recur across that song's revisions).

**Validation boundary and deep immutability.** `Library.validate()` is the only field-level judge and type-checks every field before using it as a key, sort key, enum or reference (a list, mapping, number or boolean where text is required is `INVALID_ID`, `INVALID_LABEL`, `BAD_DIGEST`, `BAD_TERMINATION` or `MALFORMED`, never an incidental `TypeError`). `None` is accepted only where the model says so: a provisional song's name, a draft cue's label and a draft's base revision. Domain containers normalise a given `list` into a `tuple` on construction, and the manifest loader copies only validated scalars into new objects (a mutable value of the wrong shape becomes an immutable `Malformed` marker that validation rejects), so a loaded value never aliases the input document: mutating the input after loading changes nothing.

**Draft versus published (ADR 0034).** A provisional draft is a `Song` with no revisions, optionally no label, and a `Draft` with zero cues. `create_draft`, `rename_song` and `edit_draft` never publish, add to a setlist or build. A setlist may only reference a song with a published revision (`UNPUBLISHED_SONG_IN_SETLIST`). `publish_draft` is an in-memory operation, not the transactional publication of ADR 0020.

**Cue kinds** (`Termination`): `legacy` (exactly one finite layer, Bus A), `finite` (prepared, no indefinite layer) and `operator_ended` (prepared, at least one indefinite layer). Layers carry only identity, asset reference, logical bus name and `finite`/`indefinite` extent: scheduling, offsets, loops and routing detail belong to ADR 0019.

## Manifest (logical, provisional)

`schema_version` 1 with `assets`, `songs` (published revisions and optional draft), `setlists`, `builds`. Ordering is explicit `position` 1..n. Violation codes: `UNSUPPORTED_SCHEMA`, `MALFORMED`, `MISSING_ID`, `INVALID_ID`, `INVALID_LABEL`, `INVALID_BUS`, `INCONSISTENT_CLOSURE`, `BUILD_CONFLICT`, `DUPLICATE_ID`, `DANGLING_ASSET`, `DANGLING_SONG`, `DANGLING_REVISION`, `INCONSISTENT_REVISION`, `BAD_ORDER`, `BAD_TERMINATION`, `BAD_DIGEST`, `MISSING_LABEL`, `UNPUBLISHED_SONG_IN_SETLIST`. Unknown keys are refused. The loader reads structure only (shapes, unknown keys, schema, explicit positions); the model judges field meaning once. Loading builds new objects and returns all of them or raises with every independent violation; the input and any earlier state are untouched. It carries no paths, device ids, transport or backend. **The dict form is a test fixture representation. No storage format, identifier scheme or digest algorithm is chosen**: `sha256` is the algorithm the cache already uses, and the legacy id scheme (digest plus occurrence) is a replaceable fixture choice; both need the ADR process before becoming a compatibility surface.

## Pinned builds and serialisation

A `Build` is an immutable snapshot. `validate_build` is the single structural validator (identities including a required, well-formed setlist id, one pinned revision per song, cue and layer relationships, and the exact asset dependency closure: every layer asset present in `build.assets`, and nothing unreferenced). Manifest loading, `dump_manifest` and readiness all use it. The manifest records a build only as pins (song and revision identities); `dump_manifest` therefore first reconstructs each build from the supplied library through the same function the loader uses and requires value equality with the supplied build (revision contents, asset digests, closure and order). Any disagreement, or a missing pinned revision or asset, raises `BUILD_CONFLICT` and nothing is returned, so a successful round-trip preserves the exact resolved build or the operation fails. A historical build stays valid and dumpable after later revisions, a changed or deleted setlist, as long as its pins still hold in the supplied library.

## Legacy USB adapter

`legacy_library(discovery, digest_of)` consumes the order of `cue.setlist.discover` and never sorts. Each cue becomes one song, one cue, one layer (Bus A) and one asset labelled with the filename; identical bytes under two names share one asset and stay two songs. Tests run the real discovery over temporary directories (numeric prefixes of every width, mixed, casing, Unicode, subdirectories, hidden and unsupported files) and compare with the discovered order, content digests and the sequence `CueApp` arms. The stick is only read.

## Profiles and reconciliation

`import_disposition`: USB-only activates when idle and defers while playing (never audio); prepared show only stages. `apply_staged`: prepared show only, idle only. `selected_build_readiness` reports, in order: `NO_SELECTED_BUILD`, `EMPTY_BUILD` (no entries), `BUILD_INVALID` (structure, with the violation codes as detail), `INCOMPLETE_CLOSURE`, `NO_PLAYABLE_CUES` (song entries but no cue; empty songs beside playable cues, and cues without layers as deliberate silence, remain valid), `ASSET_MISSING` and `ASSET_CORRUPT`. It is judged on the layers' actual closure and no other show is ever substituted. It checks logical readiness only, not a physical interface. `reconcile`: outcomes `unchanged`, `renamed` (digest match), `replaced` (same label, different bytes: a proposal, never an association), `added`, `removed`, `ambiguous` (duplicate digests); only an unchanged stick needs no explicit resolution. None of this stages, persists or activates anything, and the deployed appliance has no profile selector.

## Modes (ADR 0016)

Every start is PERFORMANCE at epoch 0 (the constructor cannot start elsewhere, so boot, recovery and reconnection cannot resume another mode). Mode values are normalised once (`normalise_mode`): a `Mode` or its exact lowercase text becomes a `Mode`, anything else is refused as `MODE_INVALID` before any rule runs, and every later comparison uses the normalised value (so a string request cannot skip the quiescence rule). `request(target, audio_active, quiesce_creative)` then refuses: a mode that is not enabled (`MODE_NOT_ENABLED`), the current mode, active or unknown audio (`AUDIO_ACTIVE`), and entry to PERFORMANCE unless creative work is attested joined (`CANNOT_QUIESCE`, including a raising hook). `admit(command, edge_epoch)` rejects any command whose physical edge belongs to another epoch (`STALE_EPOCH`, which is how a pedal held across a transition is fenced) and commands the mode does not admit. `CueApp.request_mode` refuses CREATIVE and MANAGEMENT today; `CueApp.execute(command, epoch=None)` behaves exactly as before for a current or omitted epoch. HID mappings and adapters are unchanged and pass no epoch yet. No worker, IPC, service or process exists for any future mode.

## Prepared-cue contract (ADR 0018), simulated

`PreparedCueEngine` is driven by commands and events (`started`, `ended`, `stopped`, `released`, `aborted`, `error`) and returns intents (`play`, `stop`, `release`, `abort`). Finite: natural end arms the next cue silently; early STOP re-arms the same one. Operator-ended: STOP requests the authored release and the next cue is armed only on `released`; it never ends naturally. A second STOP while STOPPING of a prepared cue requests a hard abort (`abort` intent) and stays STOPPING on the same instance: returning the intent is not confirmation. GO, navigation and further STOPs are refused, and a late `released`, `stopped`, `ended` or `started` changes nothing, until the `aborted` acknowledgement for that instance re-arms the interrupted cue; only then does GO start a new instance and fence the old one. A failed abort is ERROR with silence unconfirmed: nothing re-arms until a late `aborted` arrives, after which the operator acknowledges the error as usual. Errors (start, runtime, release) never advance. Legacy cues keep the legacy rules, including STOP ignored while STOPPING. Delayed, duplicate and stale-generation events are ignored. Release is simulated by an event: there is no fade, scheduler or audio.

## Remaining V1 boundaries and decisions to raise

- No persistence, store, publication transaction, activation, rollback or prepared-show selector (V4, ADR 0020 Proposed).
- No scheduling, loops, offsets, routing or multi-layer audio (V5, ADR 0019 Proposed).
- No creative session, capture, take, recipe, candidate or instrument entity: identities and revisions are compatible, nothing speculative exists (V7 and later).
- CREATIVE and MANAGEMENT admission tables are empty for performance commands; their operation sets arrive with V2/V7 (spec §10.4).
- Open for the owner, not decided here: the durable identifier scheme, digest algorithm and manifest serialisation (ADR 0017 "not decided"); whether `OPERATOR_ENDED`'s release bound is a cue field (ADR 0019); how the one deployed engine will eventually absorb the prepared contract (V5).
