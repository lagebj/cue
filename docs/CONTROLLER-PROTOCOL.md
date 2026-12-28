# Controller protocol (logical contract, ADR 0023)

Status: **Accepted contract (owner, 2026-12-26), implemented as a simulation only.** Code: `cue/controller/`. Tests: `tests/test_controller_*.py`. Interaction fixtures: `tests/fixtures/controller/interactions.json`. Configuration part: [CONFIGURATION-CONTRACT](CONFIGURATION-CONTRACT.md).

This is a *logical* contract. The messages are JSON-compatible values exchanged in-process with simulated controllers. It is **not a wire encoding and not a transport**. The deployed appliance does not import `cue/controller/`, opens no listener and starts no thread for it; its behaviour, the `cue.status` v1 file and the pedal mapping are unchanged. Nothing here is hardware evidence, and it does not make the ZenPad a management application.

## Ownership and authority

- `CueApp` (ADR 0012) stays the **only** authority for mode, command arbitration and cue state. The protocol is a bounded, validating front door in front of it; a controller holds no state of its own and every control it shows is advisory.
- The operation admission table is the single machine-readable form of the specification's matrix (spec §10.4, `cue/controller/operations.py`); a drift test compares it to the specification. This document does not restate it.
- GO and STOP are registered but **not exposed** to controllers (`OPERATION_NOT_EXPOSED`): they stay physical. Controllers may issue `cue.next`, `cue.previous`, `cue.reset`, mode requests, inspection and the semantic operations of the table. Pedal and keyboard paths never consult a session, snapshot or revision.
- PERFORMANCE is the only enabled mode of the deployed `CueApp`. CREATIVE and MANAGEMENT exist only when a test builds a `ModeState` that enables them, with fake capability providers. On the deployed appliance every operation that needs a real creative, storage or instrument capability reports `unavailable` (`CAPABILITY_UNAVAILABLE`).

**V3 addition (ADR 0022):** `inspect.normalization` is a read-only inspection (permission `inspect`, served in memory in every mode) returning the level policy, activity and per-asset gain state (raw printed true peak, the conservative bound used for the ceiling, and a note such as "measurement not persisted"); see [LOUDNESS](LOUDNESS.md). It changes nothing, starts nothing and `cue.status` v1 is unchanged.

**V4.1 addition (ADR 0020, ADR 0031):** the existing read-only `inspect.storage` is served by a `StorageProvider` (`cue/controller/storage_capability.py`) when one is supplied, and three siblings are added: `inspect.storage_entities`, `inspect.storage_review` (disposition and up to 16 entity identifiers) and `inspect.backup_review` (a receipt identifier). All are `inspect`-permission, admitted in every mode including PERFORMANCE, bounded, and answered from collector-fed memory: no scan, hash or I/O is done in a request, and the physical path never consults them. A new admission row serves `storage.archive` and `storage.remove` (MANAGEMENT, idle, `domain` revision, confirmation; `review_id` revalidated). The core owns the **doubled confirmation** for unbacked created content: `CapabilityProvider.confirmation_stages` reports 2, the first valid confirmation is consumed and answered `BACKUP_ACKNOWLEDGEMENT_REQUIRED`, and a second, distinct challenge bound to stage 2 must be confirmed before the provider revalidates and executes; there is no `acknowledge` field, so a caller cannot assert it (the stage record is per session, keyed by epoch, operation, revision and exact payload, bounded to 64), new codes `REVIEW_STALE`, `SELECTION_INVALID` and `BACKUP_ACKNOWLEDGEMENT_REQUIRED`, and no capability on the deployed appliance (`unavailable`, never success). The snapshot gains no member and `cue.status` v1 is unchanged. See [STORAGE](STORAGE.md).

**V4.3 addition (ADR 0031, 0037, 0042; software, simulated controller only):** the `StorageProvider` gains an optional backup service. Read-only inspections: `inspect.backup_status` and `inspect.transaction` (every mode), `inspect.media`, `inspect.archives`, `inspect.backup_plan`, `inspect.restore_plan` (MANAGEMENT). Mutating: `media.prepare` (idle; **two** distinct confirmations, the second reported as `DESTRUCTIVE_CONFIRMATION_REQUIRED`, both bound to the exact device identity and layout; refused before any confirmation is offered when the device is not eligible), `media.release`, `storage.backup` and `storage.restore` (idle, confirmed, `expect.domain`; `review_id` is the plan identity from the matching plan inspection), `storage.cancel`, and the existing `storage.archive` now executed through the store. Payloads use only the closed vocabulary: `media_id` and `archive_id` (opaque identifiers), `profile` (`performance` or `full`), `conflict` (`copy` or `skip`), `entity_ids`, `setlist_id`, `review_id`; **no path, device node, command or file name exists in any payload**. A job answers `in_progress`; its outcome is read with `inspect.transaction`. A running transaction keeps the appliance not idle. New stable reasons: `PLAN_STALE`, `TRANSACTION_ACTIVE`, `STORAGE_RECOVERY_REQUIRED`, `MEDIA_UNAVAILABLE`, `MEDIA_NOT_ELIGIBLE`, `MEDIA_NOT_PREPARED`, `MEDIA_BUSY`, `MEDIA_CHANGED`, `TARGET_INSUFFICIENT`, `ARCHIVE_UNAVAILABLE`, `ARCHIVE_INVALID`, `ARCHIVE_UNSUPPORTED_FORMAT`, `PRIVILEGE_UNAVAILABLE`, `DESTRUCTIVE_CONFIRMATION_REQUIRED`. These rows are authorised by ADR 0031, 0037 and 0042 rather than by a row of the specification matrix (their `spec` is empty). Provider hooks added for them: `preflight`, `confirmation_context`, `second_stage_reason`. Details: [BACKUP-AND-RESTORE](BACKUP-AND-RESTORE.md).

## Distinct identities and counters

| Value | Meaning | Changes when | Conflict means |
|---|---|---|---|
| `protocol`, `version` | message family and its major version (currently 1) | the contract changes incompatibly | `UNSUPPORTED_PROTOCOL_VERSION` (distinct from malformed) |
| `session` | one connection, unguessable, never reused while live | connect; closed by disconnect | `SESSION_INVALID`; reconnecting always makes a new session |
| `request` | caller-chosen identifier of one request | each request | `DUPLICATE_REQUEST`; answered without executing again |
| `seq` | per-session strictly increasing number | each request, even a refused one | `OUT_OF_ORDER_REQUEST`; gaps allowed, going back never |
| `epoch` | control epoch of the appliance (ADR 0016) | every mode change | `STALE_EPOCH` |
| state revision | counter of the observable appliance state | every state change, not heartbeats | `REVISION_STALE` or `REVISION_CONFLICT` |
| config revision | first 16 hex of the SHA-256 of the configuration file bytes | the file changes | `REVISION_CONFLICT` |
| domain revision | revision of the creative data, supplied by the capability provider; **absent (`null`, `supported: false`) when the appliance has no domain capability, never a fictional value** | the provider says so | `REVISION_CONFLICT` |

An operation that changes something names the revision(s) it was decided against in `expect` (`state`, `config`, `domain`). A mutating operation without a revision it depends on is `REVISION_REQUIRED`, evaluated **after** admission, so an operation that is merely unavailable is reported `unavailable`, not as a missing revision. Every snapshot carries the `state_revision`, `config_revision`, `domain` (`{supported, revision}`), `epoch` and session of one instant, and every response carries the current `state_revision`, `config_revision` and `domain_revision`, so a controller can always reason about its next request from an answer it already holds. Physical controls and navigation need no revision; `cue.next`, `cue.previous` and `cue.reset` accept an optional `state` expectation.

### Which operations carry which guard

Classification of the mutating operations (spec 10.3: "confirm delete, publish and configuration change explicitly with a fresh revision"; the mode and idle constraints themselves are the admission matrix, not repeated here):

| Operations | Revision required | Confirmation | Execution |
|---|---|---|---|
| `cue.next`, `cue.previous`, `cue.reset` | none (optional `state`) | none | synchronous, under the arbitration lock |
| `mode.request` | none (the epoch is bound into the confirmation) | yes | synchronous; quiescence runs outside the lock first |
| `config.stage`, `config.apply`, `config.rollback` | `config` | apply and rollback | admitted transaction, file I/O outside the lock |
| `config.discard` | none | none | in-memory |
| layer, context and draft-association edits, `generation.queue` | `domain` | none | simulated capability |
| `song.publish`, `asset.delete`, `instrument.remove`/`replace`, `synthesis.remove`/`replace`, `capture.discard` | `domain` | yes | admitted idle-only transaction (publish, removal, deletion) |
| `setlist.manage`, `draft.approve` | `domain` | none | simulated capability |
| capture, audition, session, job and route operations, drafts naming | none | none (`capture.discard` confirms) | the capability's own state decides (`NOT_ARMED`, `SESSION_STATE_INVALID`, `JOB_NOT_FOUND`, ...) |
| inspection | none | none | read-only; `prepare` runs outside the lock |

## Envelope

Request: `protocol`, `version`, `session`, `request`, `seq`, `epoch`, `operation`, `payload`, optional `expect`, optional `confirmation: {token}`. Response: the echoed correlation (only if it is a valid identifier), an `outcome`, a stable `reason`, a bounded safe `detail`, and the current state view. Outcomes: `accepted`; `rejected`; `in_progress` (admitted and still running, never "completed"); `unavailable` (admitted, but the capability is absent).

## Bounds (untrusted input)

Requests: at most 128 nodes, depth 4, strings 256, keys 64, lists and maps 16 entries, 2048 bytes serialised, integers up to 2^53, no NaN or infinity. Snapshots have larger limits (1024 nodes, depth 6, 256 items, 16384 bytes). The check is iterative and cheap, so a hostile or cyclic structure is rejected in bounded time with bounded output. Payload fields come from one global vocabulary: no operation accepts a path, a shell command or a device identifier.

## Request lifecycle: reservation is not admission

A request passes through distinct steps, none of which implies the next: **received**, **structurally validated**, **reserved** (its identity and sequence number are recorded so a replay is recognised; this grants nothing), **admitted** (one decision under the appliance arbitration lock), **executing**, **completed** or **failed**. For work whose completion cannot be confirmed (a cue termination, ADR 0018) the appliance's own unconfirmed-termination state applies and is never replaced by a controller answer.

Admission is the single point where a request becomes an operation. Under the arbitration lock it establishes that: the request still belongs to the **live session object that reserved it** (a closed session, or any other session, never matches); no later request of the same session was admitted first (a **superseded request is refused with `OUT_OF_ORDER_REQUEST`**, never executed late or in reverse order; concurrent requests are therefore resolved by admission order, first admitted wins, and a client that needs ordering waits for the answer); the control epoch is current; mode, playback, idleness, capability and permission still admit it; the expected revisions match; and a required confirmation is valid and unspent.

- **Disconnect before admission:** the request is refused (`SESSION_INVALID`), nothing executes. **Disconnect after admission:** the admitted operation keeps its own lifecycle; nothing is cancelled, completed or rolled back on its behalf, and a configuration proposal it staged is dropped with the session unless an admitted apply is already consuming it: the apply **pins the exact validated proposal at the admission step**, so neither a disconnect, another session, a newer epoch nor a discard can take it away before it executes.
- At most 4 live sessions and 4 outstanding requests per session; a new connection never evicts another. A bounded history of 64 request identifiers detects duplicates; the reserved sequence number catches anything older, including after eviction. Session identities embed a monotonic counter, so an identity is never reused during the life of the process, whatever the random source returns.
- Connecting executes nothing and returns a fresh authoritative snapshot. Reconnecting invalidates the old session: its staged configuration is dropped, queued requests are void, nothing is retried and **no GO is ever retried**. Physical GO and STOP need no session.

**Foreground operations and idleness.** *Safely idle* means no playback, no unconfirmed termination, no outstanding admitted transaction **and no creative foreground operation**. The foreground slot (spec 8.10.8) holds a capture, an audition, a qualified live generation or an explicitly selected foreground offline generation; background and pending jobs never count, and are never inferred from CPU use. While it is occupied every mode change is refused (`NOT_IDLE` at the matrix, `AUDIO_ACTIVE` from `CueApp.request_mode`, which enforces it for any caller through a quick, non-blocking probe the deployed appliance does not register) and so is every idle-only operation. A mode change is never an implicit STOP: the refused request changes no mode, epoch or activity, physical STOP keeps its meaning, and after the operation ends by STOP the same request is admitted. Entering PERFORMANCE additionally needs creative work verified quiescent after the slow quiesce step, so a reported success cannot bypass the check; unknown counts as active.

**Conflicting delayed operations.** Slow preparation may finish in any order. Operations that decide the same piece of simulated state without advancing the domain revision (audition route and selection, the foreground slot, session arming, the job queue; `operations.RESOURCES`) are ordered by **admission**: at commit, under the lock, a result whose operation was admitted before one that already committed on that resource is dropped with `OPERATION_SUPERSEDED` and applies nothing. Unrelated operations and read-only inspection are never invalidated, and a request that named a domain revision is additionally refused (`REVISION_CONFLICT`) if it moved. The ordering state is one counter pair per resource class, so it is bounded by construction, and the slow step is still outside the lock. This is the simplest fence for the simulation; the real creative runtime may need richer semantics and will be specified with its own ADR.

**Session organisation and rendering policy** are independent attributes of a session (`session.create` `kind`: planned or exploratory; `rendering`: immediate or deferred). All four combinations exist; neither is inferred from the other and an absent value stays unspecified (the spec's proposed default for multi-cue sessions is not an accepted decision). Only a **deferred** session in capture refuses heavyweight generation (`OPERATION_STATE_INVALID`); under an immediate policy a request may be queued but nothing runs beside the capture, the queue stays bounded and the other admission rules still apply. STOP finalises a capture and starts no generation in either policy.

## Confirmation

Destructive or consequential operations need two steps. The first request is answered `CONFIRMATION_REQUIRED` with a token (the consequences are computed outside the lock). The token is an HMAC bound to **session, control epoch, operation, exact payload and the authoritative revision or proposal digest** the decision rests on, plus a per-session nonce. It is **single use**: a session has at most one outstanding confirmation (a newer request supersedes it), a token is spent when it validates, and a token cannot be used again with a new request identifier even when the data revision did not advance. A mismatch (another payload, session, epoch or revision) is `CONFIRMATION_INVALID` and does not spend the outstanding token.

## Admission order

Exposure (`OPERATION_NOT_EXPOSED`), permission (`UNAUTHORIZED`), payload and revision shape (outside any lock), then, under the arbitration lock, session and ordering, epoch (`STALE_EPOCH`) and the single admission function: active playback first for the rows that forbid it, then mode, then safe idleness (`NOT_IDLE`), then capability. A visible ERROR, unconfirmed audio termination or an outstanding admitted transaction is **not** safely idle. Refusals change nothing. Protocol-level refusals at reservation (duplicate, order, outstanding limit, unknown session) are answered without taking the application lock.

## Execution boundary: what runs under the arbitration lock

The lock (`CueApp.atomically`) protects mode, epoch, cue state, revision counters and short, bounded, in-memory decisions and commits. It is **never** held during configuration or other file I/O, capability preparation, quiescence, consequence text, snapshot delivery or sink calls, so none of them can delay physical GO or STOP (demonstrated with stalled fakes, with physical commands asserted to complete while the slow step is still blocked).

- **Provider boundary** (`CapabilityProvider`): quick, in-memory calls under the lock are `available`, `domain_revision`, `activity`, `is_quiescent` and `handle`, the **commit** of an operation. Slow calls outside every lock are `prepare` (no visible effect), `consequences` and `quiesce` (cancel and join). A prepared result is committed only after the core re-checks the control epoch, the mode and the domain revision under the lock; a stale result is dropped (`STALE_EPOCH` or `REVISION_CONFLICT`) and never applied to a newer mode or revision, and an earlier mode is never restored to finish stale work. A provider exception is `INTERNAL_ERROR` with no raw text and leaves nothing admitted.
- **Idle-only transactions** (configuration changes, publication, provisioning, removal, deletion) are registered with `CueApp` (`begin_transaction`, released on every completion path) at admission. While one is outstanding `request_mode` is refused (`NOT_IDLE`) and so is every other idle-only operation; the mode it was admitted in cannot change underneath it. A mode transition that wins the race instead makes the transaction fail admission. The transaction counter only counts: it starts, stops and advances nothing, and the physical path never consults it.
- **Mode requests** are admitted and confirmed first; leaving CREATIVE then quiesces outside the lock and the transition is revalidated under it (`is_quiescent`); slow or failed quiescence is `CANNOT_QUIESCE`, never a false PERFORMANCE.

## Reason codes

`cue/controller/codes.py` is the registry: unique UPPER_SNAKE codes, each with a category and a fixed safe meaning; the mode mechanism's codes and the matrix's names are reused unchanged, and a provider reason outside the registry is never relayed. Diagnostic text is sanitised (`diagnostics.safe_text`): control characters, absolute paths, serials and credential-like assignments are removed and the length is bounded.

## Snapshots, freshness, backpressure

**Coherence.** Mode, epoch, cue state, state revision, operation availability, activity, domain revision and the requester's staged proposal are read in one atomic section and describe one instant; only the file-derived configuration revision is read just before it, outside the lock. **Delivery.** `pump()` offers a fresh snapshot to each attached sink in turn on the calling thread; a sink that blocks stalls that call and the sinks behind it, never the appliance. `pump(session)` serves one consumer, so a transport can drive each consumer from its own thread; independence between consumers is demonstrated only in that form. A conflating sink keeps the latest snapshot only (no backlog); a bounded queue drops the oldest and counts it. A heartbeat every 0.25 s is the driving caller's job.

**Stream establishment.** The receiver's authoritative stream is established by the connection lifecycle, not by a snapshot: `SnapshotLink.establish(welcome)` takes the welcome of a genuinely new connection and makes its (instance, session) the one stream accepted; its first snapshot may carry a lower sequence than any earlier stream. Every other snapshot is ignored without touching the accepted state or its age: one from a disconnected or superseded session, an older application instance, one delivered after the connection was lost (until a new welcome establishes a stream), and a replayed or reordered one. Only the current stream is remembered, so nothing grows.

**Validation and ownership.** The whole logical snapshot (protocol, version, type, identities, sequence, epoch, mode, state, revision types, the activity foreground and job lists, the configuration support, revision, staged proposal and changes and recovery flag, the domain support and revision, the operation lists, and size and collection limits; an unsupported capability carries no data and a supported one carries its required fields) is validated before it is accepted; an unsupported version is reported as `incompatible`, a malformed one as `invalid`, and neither replaces the last accepted snapshot, refreshes freshness or raises. An accepted snapshot is stored as a deeply immutable copy: changing the message the caller passed or the view the receiver returned cannot change what is displayed. The simulated client adopts a session, epoch and context only from messages the receiver accepted.

A consumer decides freshness itself with the `cue.status` v1 rules (stale after 2 s; replayed or reordered snapshots do not refresh). `cue.status` v1 is unchanged and accepts nothing back. The logical bounds above are **not** verified wire-encoding byte limits.

## Representative interactions

Replayed against the real core by `tests/test_controller_interactions.py`: connect and read authoritative state; idle navigation that starts nothing; controller unplugged during playback; stale request after reconnect; MANAGEMENT configuration proposal and confirmation; creative command refused in PERFORMANCE; simulated capture and audition admission; foreground STOP independent of background work.

## Open decisions for the owner

- GO and STOP are not exposed to controllers (implementation choice, the safe one). Exposing them would need an explicit decision.
- `in_progress` and `unavailable` as outcome names, and the numeric bounds above, are implementation choices that can be revised before any wire encoding exists.
- The permission set (`inspect`, `navigate`, `mode`, `creative`, `management`, `configure`) is granted by a simulated authoriser; the real pairing and authentication belong to ADR 0026.

## Rehearsal, timing profiles, layer gain and timing behaviour (accepted contract 2026-12-27, not implemented; no wire operation added)

The specification refinement of 2026-12-27 (spec §10.4, ADR 0039 to 0041, Accepted contracts) names semantic operations for REHEARSAL, timing profile review, layer gain and timing behaviour. They are **illustrative**: this document and the implemented registry are unchanged, no operation, reason code or message is added, and an implementing milestone must add each through the existing admission order, guards and registry (ADR 0023). No wire encoding is implied.

## Deferred (V11, ADR 0026 stays Proposed)

Wire encoding and framing; physical transport (Android Open Accessory or another wired link); pairing and authentication technology; the ZenPad application and kiosk behaviour; enabling CREATIVE or MANAGEMENT on the appliance; real creative, capture, generation, audition, instrument and storage capabilities; activation of the configuration service on the installed appliance; physical qualification (A26, A27). No networking is introduced or permitted.
