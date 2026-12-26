# Controller protocol (logical contract, ADR 0023)

Status: **Accepted contract (owner, 2026-12-26), implemented as a simulation only.** Code: `cue/controller/`. Tests: `tests/test_controller_*.py`. Interaction fixtures: `tests/fixtures/controller/interactions.json`. Configuration part: [CONFIGURATION-CONTRACT](CONFIGURATION-CONTRACT.md).

This is a *logical* contract. The messages are JSON-compatible values exchanged in-process with simulated controllers. It is **not a wire encoding and not a transport**. The deployed appliance does not import `cue/controller/`, opens no listener and starts no thread for it; its behaviour, the `cue.status` v1 file and the pedal mapping are unchanged. Nothing here is hardware evidence, and it does not make the ZenPad a management application.

## Ownership and authority

- `CueApp` (ADR 0012) stays the **only** authority for mode, command arbitration and cue state. The protocol is a bounded, validating front door in front of it; a controller holds no state of its own and every control it shows is advisory.
- The operation admission table is the single machine-readable form of the specification's matrix (spec §10.4, `cue/controller/operations.py`); a drift test compares it to the specification. This document does not restate it.
- GO and STOP are registered but **not exposed** to controllers (`OPERATION_NOT_EXPOSED`): they stay physical. Controllers may issue `cue.next`, `cue.previous`, `cue.reset`, mode requests, inspection and the semantic operations of the table. Pedal and keyboard paths never consult a session, snapshot or revision.
- PERFORMANCE is the only enabled mode of the deployed `CueApp`. CREATIVE and MANAGEMENT exist only when a test builds a `ModeState` that enables them, with fake capability providers. On the deployed appliance every operation that needs a real creative, storage or instrument capability reports `unavailable` (`CAPABILITY_UNAVAILABLE`).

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
| domain revision | revision of the creative data, supplied by the capability provider | the provider says so | `REVISION_CONFLICT` |

An operation that changes something names the revision(s) it was decided against in `expect` (`state`, `config`, `domain`); a mutating operation without the required one is `REVISION_REQUIRED`.

## Envelope

Request: `protocol`, `version`, `session`, `request`, `seq`, `epoch`, `operation`, `payload`, optional `expect`, optional `confirmation: {token}`. Response: the echoed correlation (only if it is a valid identifier), an `outcome`, a stable `reason`, a bounded safe `detail`, and the current state view. Outcomes: `accepted`; `rejected`; `in_progress` (admitted and still running, never "completed"); `unavailable` (admitted, but the capability is absent).

## Bounds (untrusted input)

Requests: at most 128 nodes, depth 4, strings 256, keys 64, lists and maps 16 entries, 2048 bytes serialised, integers up to 2^53, no NaN or infinity. Snapshots have larger limits (1024 nodes, depth 6, 256 items, 16384 bytes). The check is iterative and cheap, so a hostile or cyclic structure is rejected in bounded time with bounded output. Payload fields come from one global vocabulary: no operation accepts a path, a shell command or a device identifier.

## Sessions, ordering, confirmation

- At most 4 live sessions and 4 outstanding requests per session; a new connection never evicts another. A bounded history of 64 request identifiers detects duplicates; the sequence number catches anything older.
- Connecting executes nothing and returns a fresh authoritative snapshot. Reconnecting invalidates the old session: its staged configuration is dropped, queued requests are void, nothing is retried and **no GO is ever retried**.
- Destructive or consequential operations need two steps. The first request is refused with `CONFIRMATION_REQUIRED` and a stateless HMAC token bound to session, epoch, operation, payload and the current revisions or proposal digest; repeating the request with the token executes it. Any change in between voids the token (`CONFIRMATION_INVALID`).

## Admission order

Exposure (`OPERATION_NOT_EXPOSED`), permission (`UNAUTHORIZED`), epoch (`STALE_EPOCH`), then the single admission function: active playback first for the rows that forbid it, then mode, then safe idleness (`NOT_IDLE`), then capability. A visible ERROR or unconfirmed audio termination is **not** safely idle. Refusals change nothing. Protocol-level refusals (duplicate, order, outstanding limit, invalid session) are answered without taking the application lock.

## Reason codes

`cue/controller/codes.py` is the registry: unique UPPER_SNAKE codes, each with a category and a fixed safe meaning; the mode mechanism's codes and the matrix's names are reused unchanged, and a provider reason outside the registry is never relayed. Diagnostic text is sanitised (`diagnostics.safe_text`): control characters, absolute paths, serials and credential-like assignments are removed and the length is bounded.

## Snapshots, freshness, backpressure

The core publishes the latest snapshot per consumer (conflating, never a backlog) with a heartbeat every 0.25 s; delivery runs outside the application lock, and a stalled or broken consumer cannot disturb the appliance or other consumers. A consumer decides freshness itself with the `cue.status` v1 rules (stale after 2 s; replayed or reordered snapshots do not refresh; the stream is keyed by instance and session). `cue.status` v1 is unchanged and accepts nothing back.

## Representative interactions

Replayed against the real core by `tests/test_controller_interactions.py`: connect and read authoritative state; idle navigation that starts nothing; controller unplugged during playback; stale request after reconnect; MANAGEMENT configuration proposal and confirmation; creative command refused in PERFORMANCE; simulated capture and audition admission; foreground STOP independent of background work.

## Open decisions for the owner

- GO and STOP are not exposed to controllers (implementation choice, the safe one). Exposing them would need an explicit decision.
- `in_progress` and `unavailable` as outcome names, and the numeric bounds above, are implementation choices that can be revised before any wire encoding exists.
- The permission set (`inspect`, `navigate`, `mode`, `creative`, `management`, `configure`) is granted by a simulated authoriser; the real pairing and authentication belong to ADR 0026.

## Deferred (V11, ADR 0026 stays Proposed)

Wire encoding and framing; physical transport (Android Open Accessory or another wired link); pairing and authentication technology; the ZenPad application and kiosk behaviour; enabling CREATIVE or MANAGEMENT on the appliance; real creative, capture, generation, audition, instrument and storage capabilities; activation of the configuration service on the installed appliance; physical qualification (A26, A27). No networking is introduced or permitted.
