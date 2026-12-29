# Backup, restoration and storage reclamation (V4.3)

Status: **software complete and merged (PR 30); simulation-tested; no hardware evidence.** Everything below is exercised with real
temporary store and archive files, a simulated removable-media layer, a mock privileged helper and a simulated controller.
Real removable media, USB removal, a clean second appliance, power loss and the ZenPad screens are **NOT RUN**
([V2-QUALIFICATION](V2-QUALIFICATION.md), A21, A22, A42, A46). Decisions: [ADR 0031](adr/0031-setlist-export-archival-and-restoration.md)
(contract), [ADR 0037](adr/0037-portable-directory-archive.md) (archive), [ADR 0036](adr/0036-durable-asset-and-metadata-persistence.md)
(store), [ADR 0020](adr/0020-storage-policy-and-transactional-publication.md) (reclamation), and, **Proposed**,
[ADR 0042](adr/0042-removable-backup-media-preparation-and-privilege-boundary.md) (media preparation and the privilege
boundary; see [MEDIA-PREPARATION](MEDIA-PREPARATION.md)).

Code: `cue/archive/` (format, writer, reader), `cue/backup/` (service, status), `cue/store/evidence.py` and the evidence and
archival methods of `cue/store/store.py`, `cue/media/` (discovery, preparation, targets), the V4.3 operations of
`cue/controller/storage_capability.py`. Tests: `tests/test_archive_*.py`, `tests/test_store_evidence.py`,
`tests/test_backup_service.py`, `tests/test_backup_controller.py`, `tests/test_media_*.py`.

## What it does

| Capability | Operation (MANAGEMENT, idle only) | Result |
|---|---|---|
| Discover media | `inspect.media` | opaque media identity, role, capacity, filesystem family, eligibility; never a path, node or serial |
| Prepare a spare stick | `media.prepare` (two distinct confirmations bound to the exact device) | exFAT, label `CUE_BACKUP`, versioned Cue marker; formatting is **not** secure erasure |
| Review a backup | `inspect.backup_plan` | profile, scope, songs and revisions, closure, bytes, space on the medium, what the profile does not cover |
| Back up | `storage.backup` | archive written once, read back from the medium, verified, then a receipt |
| Show freshness | `inspect.backup_status` (every mode) | per song: never exported, exported and verified, partially backed up, modified since, last attempt interrupted or failed, archived locally, removed without backup, restored from archive |
| List archives | `inspect.archives` | complete archives on a prepared medium; incomplete ones listed as incomplete |
| Review a restore | `inspect.restore_plan` | conflicts, bytes to copy and already present, capabilities this release cannot play, nothing activated |
| Restore | `storage.restore` | copy or skip conflicts; never overwrite; never activate, arm or play |
| Archive material | `storage.archive` (existing contract, now real) | tombstone and metadata first, then physical reclamation of exactly the unreferenced bytes |
| Cancel | `storage.cancel` | cooperative, at the next safe boundary; preparation is never cancellable |
| Progress and outcome | `inspect.transaction` | state, phase, byte progress, result; asynchronous jobs answer `in_progress` |

A job is a **storage transaction**: one at a time (`TRANSACTION_ACTIVE`), admitted only while idle and in MANAGEMENT, and while
it runs the appliance is not idle, so the mode cannot change under it. No operation here starts audio, changes the active
setlist, or deletes anything except explicit archival of a reviewed, confirmed selection.

## Plans and confirmation

`inspect.backup_plan` and `inspect.restore_plan` return a `plan` identity: a digest of the store revision, the exact song
revisions, the dependency closure, the medium identity and its topology and (restore) the archive manifest digest. Execution
recomputes it from the **current** state and refuses `PLAN_STALE` unless it is unchanged; the store revision is also an
`expect.domain` of the request, so the core answers `REVISION_CONFLICT` first. Confirmation tokens are single use and bound
to session, epoch, operation, payload, revision, and, for media preparation, the device identity and layout. Preparation
is refused before any confirmation is offered (`preflight`) for a boot device, a store device, an import stick or any
protected or unknown device.

## Archive format 1 (ADR 0037)

A directory named `CUE_<date>_v<NNN>_<6 hex>` (generated; never operator-typed; at most 64 characters so it is a controller
identity). While it is written it is `<name>.partial`. Contents: `manifest.json` (strict schema; embedded library structure
of exactly the exported songs and, for a setlist, that setlist; asset table with sizes, digests and chunk lists; profile;
required and reserved capabilities; creation date and clock quality; no path, no device, no owner), `assets/<aa>/<digest>.<NNNNN>`
(chunks of at most 1 GiB and at most the medium's file-size limit), and `COMPLETE`, written last, naming the manifest digest and
size. The only transition to a valid archive is a non-overwriting rename of the verified partial directory followed by a
directory sync. Consequences: a medium removed or a process killed at any point leaves either nothing, or a visibly
incomplete `.partial`, never a valid-looking archive; the original is never modified; existing archives are never touched.

Performance profile: the approved immutable revisions and their closure (and, for a setlist, the setlist). Full-project profile:
additionally every published revision, the editable draft and its material. A Performance backup does **not** cover editable
material (a draft, earlier retained revisions and editable-role assets), and the plan says so. Required capabilities are derived from content (`legacy_cue` is playable today; composite
scheduling, sustained layers and bus routing are stored and reported but are unplayable until the later playback milestones); a
newer format is refused with `ARCHIVE_UNSUPPORTED_FORMAT` and an update message; unknown reserved capability metadata is
preserved in the archive and reported, never interpreted or silently dropped. Since PR 30 it is also preserved locally: a restored build keeps it, and every later publication of the same songs inherits it ("PR 30 remediation, round 2").

## Receipts and evidence

Receipts are history, never retention roots. They live in `receipts/<uuid>.json` in the store (strict decoding; a corrupt or
newer document is reported and never counts). A `started` receipt is written **before the first byte** goes to the medium, so
a process that dies reads as `interrupted` after restart. A verified receipt binds profile, scope, the exact song revisions and
the dependency closure, the medium label and the manifest digest, and is the only thing that counts as coverage for the
revision it names. A failed, cancelled, interrupted or unconfirmed attempt creates **no** removal eligibility and never
invalidates an earlier verified receipt. Bounds: latest verified per (profile, scope, setlist, exact revisions), the five most
recent failures, 512 verified, 64 restore records, 512 tombstones. Every evidence write raises the one domain revision by exactly
one, so older reviews and confirmations become stale. If directory durability of a receipt cannot be confirmed it reads
`unverified` until `reconcile()`.

## Transactions and uncertain durability

* **Export:** intent `export` holds the closure (so recovery cannot delete it) without holding the writers lock during the
  stream; stream once from the store to the medium (no local temporary archive); read the archive back **from the medium** and
  verify every digest and size; write `COMPLETE`; rename; sync the parent. Source corruption, removal of the medium (`TARGET_REMOVED`),
  replacement (`MEDIA_CHANGED`), a full medium (`TARGET_FULL`), a write error (`TARGET_IO`) and a failed sync (`SYNC_FAILED`, uncertain)
  are distinct, stable codes. Uncertain durability is reported as uncertain and is not a backup.
* **Restore:** the archive is validated completely (manifest, structure, every chunk and the whole-asset digest) **before any
  mutation**; then one `commit_library` transaction streams verified content into the store with shared admission (a reserve
  refusal changes nothing); identities that collide with anything local are restored as a copy (all identities remapped) or
  skipped; nothing is merged, overwritten or activated. A restore record is evidence only.
* **Archival:** a store transaction of its own (`archive` intent): protection and idleness are re-checked by the store itself,
  the tombstone and catalog are committed first (the commit point), and physical reclamation follows through the same collector as
  recovery. The result separates the committed metadata from physical completion; bytes are reported freed only after they were
  removed and stay accounted until then.

## Reclamation and the doubled confirmation

The appliance, not the controller, owns the acknowledgement. Created or approved material without a verified backup of its
**current** revision needs the second, distinct confirmation (`BACKUP_ACKNOWLEDGEMENT_REQUIRED`); a verified receipt removes the
need, a failed or stale one does not. The second confirmation never overrides protection: material held by the active or previous
performance, a setlist, another build, a pin, a transaction or a running export is refused by the store. `storage.remove` of
disposable drafts has no durable representation and returns `SELECTION_INVALID`; it never reports success. The optional
"Review material for removal" after a verified backup deletes nothing.

## Representative measurements (devcontainer, simulated medium, not hardware)

Real files in temporary directories; stem content is random; chunk size 64 MiB. "Peak local scratch" is the largest increase of
allocated bytes in the store directory while a backup ran.

| Songs × stem | Payload | Archive | Backup | Restore | Peak local scratch | Peak RSS |
|---|---|---|---|---|---|---|
| 3 × 1 MiB | 3 MiB | 3.0 MiB | 0.01 s | 0.02 s | 4 KiB | 28 MiB |
| 12 × 8 MiB | 96 MiB | 96 MiB | 0.4 s | 0.2 s | 8 KiB | 29 MiB |
| 24 × 16 MiB | 384 MiB | 384 MiB | 1.9 s | 0.9 s | 8 KiB | 29 MiB |
| 4 × 256 MiB | 1 GiB | 1 GiB (16 chunks) | 2.4 s | 2.4 s | 8 KiB | 29 MiB |

Memory and local scratch are independent of payload size (streaming, one chunk buffer). Archive overhead is the manifest and one
marker. Timings on a USB stick will be bounded by the stick, not by these figures.

## PR 30 remediation (independent review F01 to F07)

Same format 1, same ADRs; nothing here is hardware evidence.

**Coverage is semantic (F02).** Coverage is judged one receipt at a time against structural fingerprints of the *current* song: a
playback fingerprint (identity, label, the latest revision's cues, layer selections, gains and content digests) and an editable
fingerprint (every revision and the draft). A Performance receipt can cover only playback; a song that has a draft, more than one
revision or editable-role assets needs a Full receipt whose editable fingerprint still matches and whose closure is complete.
Identical audio under another structure is not covered, partial receipts are never combined, and a stale plan cannot authorise
deletion (the review identity includes the fingerprints). The original unsafe case (a Performance backup of a song with a draft
reporting `backed_up`) is a regression test in `tests/test_backup_semantic_coverage.py`.

**A Performance backup is the published build (F03).** It is derived from an immutable published build (named, else active, else
the newest for the setlist; `NO_PUBLISHED_BUILD` otherwise) and carries a `build` block: the build's order, exact revisions, pinned
gains, policy and capability metadata. Restore re-creates it as a new *inactive* build (`restore_build`) with the original pins and
metadata; it never activates, selects or plays anything. A partial restore that could not preserve the metadata is refused before
any mutation. An unknown required capability stays visible after restore, restart and a later backup, and keeps readiness
restricted (`playback_support`).

**Archive I/O is bound to the confirmed volume and archive (F04).** A claimed medium is anchored by a held directory descriptor on
the confirmed mount root, verified to be the mount root of exactly that device (kernel device number from sysfs, parent device
different); every archive path goes through `/proc/self/fd/N`, so an unmounted or replaced volume cannot redirect a write to the
appliance's own disk. Identity is re-proved at every boundary (fresh at manifest, verifying and completing) and once lost stays
lost. Finalisation is `renameat2(RENAME_NOREPLACE)`; a competing name is `NAME_EXISTS`, never overwritten. Restore opens the archive
beneath the held descriptor without following links, verifies it completely, and only then compares the plan identity (which
includes the verified manifest digest) with the one reviewed: a different archive is `PLAN_STALE`. Media views state `uses`
(`read`, `restore`, `backup`, `prepare`, `release`): a read-only medium is a restore source and never a backup destination
(`MEDIA_READ_ONLY`). `media.release` performs `syncfs` on the held volume and reports `safe_to_remove` only when the kernel confirmed
it and nothing changed since; otherwise the state is `unknown`.  *(Superseded by round 2: synchronisation alone is never "safe to remove"; see R06.)*

**Receipt failure settles everything (F05).** Four distinct outcomes: archive failed; archive created but not verified (interrupted);
archive verified but evidence not recorded (`verified_unrecorded` / `verified_unconfirmed`, code `EVIDENCE_NOT_RECORDED`); fully
recorded. The in-process claim, the export protection and the attempt are released on every path, including a refused admission, a
filesystem error and an unexpected exception. Such an archive is never eligible for removal. `storage.reconcile` (MANAGEMENT, idle,
at most five interrupted attempts per run) re-verifies the archive byte for byte, matches it to what the attempt promised (profile,
revisions, closure, fingerprints) and only then records it.

**Controller responsiveness (F06).** Nothing slow runs under the arbitration lock. The scan a `media.prepare` confirmation is bound to
is observed by the provider outside the lock (`observe`, bounded by `ControllerCore.OBSERVE_TIMEOUT`; no answer in time is
`STORAGE_UNRESPONSIVE`, nothing changed), `media.release` does its synchronisation in `prepare`, and backup, restore, prepare and
reconcile are background jobs. Confirmation, binding and idle rules are unchanged. `tests/test_backup_controller_responsiveness.py`
blocks the scan, the filesystem and the synchronisation and shows status, the snapshot, physical STOP and a second controller stay
prompt.

**Honest capabilities (F07).** `storage.remove` (removal that is not an archival) has no durable representation and is listed
unavailable (`CAPABILITY_UNAVAILABLE`) in its own row; it is never offered and never returns success. `storage.archive` is real.
Without a backup service every storage and media operation is unavailable. Setlist-level reclamation is not offered: reclamation
is per song and operator-driven.

**Owner decisions recorded (PR 30 brief).** (1) Privileged USB formatting is accepted as a direction, subject to independently
enforced device safety (ADR 0042 itself stays Proposed). (2) Cue Core stays unprivileged. (3) Storage reclamation stays operator
driven. (4) A Performance-only backup does not establish complete editable coverage. (5) Published builds are exported and restored
faithfully from their immutable state. (6) Unsupported required capability metadata is never silently discarded. (7) Unknown or
ambiguous device identity is a refusal. (8) Incomplete backup evidence never authorises removal. (9) Application-derived generic
media naming stays mandatory. (10) V4T and V5 stay outside PR 30. (11) Physical qualification of destructive USB preparation is a
separate controlled activity.

## PR 30 remediation, round 2 (independent review R01 to R08)

Same format 1 and ADRs; ADR 0042 stays **Proposed**. Everything below is verified software behaviour against simulated media unless a
row says otherwise; no physical device was touched.

**R01 destructive confirmation is carried end to end.** The server builds one immutable confirmation context from its own
observation (media identity, kernel disk sequence, device number, capacity, topology revision, operation) and binds it into both
confirmation tokens. The core hands that exact context to `prepare_confirmed`, which passes it to `stage_prepare(authorised=...)`. A
fresh discovery only *validates* it: a different instance behind the same media identity (a replacement with the same capacity, label
and media id but another disk sequence) is `MEDIA_CHANGED` at every later handoff (after the final consumed confirmation, before job
admission, before the manager executes, inside the privileged request). A controller payload can never carry or override the context
(`INVALID_PAYLOAD`). The former `start_prepare` bypass is removed. `tests/test_backup_prepare_binding.py`.

**R02 the helper's binding, and an enforced gate.** See [MEDIA-PREPARATION](MEDIA-PREPARATION.md) "Kernel binding" for the table of
what is established by implementation, by platform behaviour or only by qualification. In short: the destructive path is **closed
by an enforced constant** (`QUALIFICATION = None`) that a configuration file alone cannot open; the partition table is written
in-process through the retained descriptor (no `sfdisk`); the marker is written through an anchored descriptor with short-write checks.

**R03 a confirmed backup is one immutable selection.** `_run_backup` takes ONE store snapshot, plans from it, builds the source from
it and gives the store the expected generation and selection sequence at `begin_attempt`; a library change between plan validation and
attempt admission is `PLAN_STALE`, never a different export. Performance `not_covered` now follows the semantic coverage model
(earlier retained revisions count as editable material). `tests/test_backup_source_binding.py`.

**R04 restore is atomic and preserves capabilities.** The restored library AND its inactive build are committed in one catalog commit
(`commit_library(restored_build=...)`); every crash boundary is all-or-nothing after restart. A restore of a partial selection that
cannot re-create the performance reports `restored_without_build` and says so. Unknown required capabilities and reserved metadata
are inherited by every later publication of the same songs, so republishing, editing, copying, restart and re-export never discard
them. No timing semantics are implemented (V4T). A published build that pins timing (V4T T3) is refused by planning, confirmation, the worker and the store's attempt admission until archive format 2 exists (T5); no partial format 1 archive, receipt or reclamation authority results. The pure viability evaluator already measures the prospective archive format 2 manifest including its `capabilities.stated` provenance field (exact, or bounded by `required`); writing, reading and restoring it is T5. **V4T T4 (coverage and identity machinery, pure, in review):** the structural fingerprints and the export reconstruction identity gain a timing component **only** for songs or exports with actual timing dependencies (absent otherwise, so every V4.3 receipt, fingerprint and identity is unchanged); one canonical interpretation (`cue/domain/reconstruction.py`) serves the intended source and a manifest-derived reconstruction; a Performance export binds exactly its own build's pins (not the working profile, the newest revision or another build's pins); stated and derived capabilities are separate facts; contradictory timing facts refuse the export. A legacy receipt keeps covering unchanged timing-independent playback material and never acquires timing coverage; one build's export does not cover a second pin and partial receipts are never combined. **This does not mean Cue can create or restore a complete timing-aware USB backup: no archive carries timing before T5, no production code can produce a timing-aware receipt, and the staged-delivery refusals above remain.** See ADR 0043 "T4 implementation record". `tests/test_backup_restore_atomicity.py` (forked-process crash tests).

**R05 evidence is durable before it authorises anything.** (a) A non-durable receipt returns `offer: null`; the removal offer exists
only on durable evidence. (b) Reconciliation evaluates the durability `settle_unrecorded` reports; an unconfirmed record is
`reconciled_unconfirmed` (`ok: false`), never success. (c) A receipt stores an *export identity* (scope, setlist, published build id,
policy, ordered exact revisions, pinned gains by content digest, required capabilities, reserved metadata); reconciliation requires
the archive on the medium to match it, so the same audio under different approved semantics is `archive_differs_from_attempt`.
(d) The whole volume is synchronised and its identity re-proved *before* the receipt is written; a failed sync is `SYNC_FAILED`,
uncertain, and not a backup. `tests/test_backup_evidence_durability.py`.

**R06 safe removal states.** `in_use`, `mounted`, `synchronised` (flushed but still mounted: **not** safe), `safe_to_remove` (the
confirmed filesystem is no longer mounted), `absent` (nothing claimed about its last writes), `unknown` (a sync or release failed, or
the medium changed since). The release record holds the ORIGINAL confirmed instance, layout and mount, never a fresh observation. Cue
Core has no mount privilege: on the Linux class `can_unmount()` is false, so the status stays `synchronised` and the response says the
release capability is unavailable. A deployment with a restricted release capability is represented only by a simulation.

**R07 bounded, responsive execution.** `storage.archive` (metadata commit and physical reclamation) is admitted under the lock and run
by the one bounded storage job; the outcome is read with `inspect.transaction`. Device observation uses at most
`OBSERVE_WORKERS` (2) daemon workers that retire when idle; a saturated observer refuses at once (`STORAGE_UNRESPONSIVE`). Mutual
exclusion and idle-only restrictions are unchanged. `tests/test_backup_controller_responsiveness.py`.

**Status vocabulary.** *Verified software behaviour:* R01, R03 to R07 above, and the gate. *Simulated media:* every device, mount and
helper test. *Unsupported capabilities:* `storage.remove`, unmount from Cue Core, destructive preparation in this release.
*Disabled destructive functionality:* USB preparation (`QUALIFICATION = None`; the Cue-side preparer is disabled by default).
*Outstanding hardware qualification:* Q43-13 to Q43-18, NOT RUN.

## PR 30 remediation, round 3 (independent review N01 to N05)

Same format 1 and ADRs; ADR 0042 stays **Proposed**; appliance-side formatting stays **disabled in code**. Software behaviour against
simulated media only; no physical device was touched.

**N01 reconciliation has the same durability contract as a backup.** Both call one function, `archive.writer.prove_durable`: the
parent directory is synchronised, then the whole confirmed volume (`syncfs`), proved on the same anchored descriptor before and
after. Reconciliation runs it on the fully verified archive *before* `settle_unrecorded`. A failed sync, a replaced or removed medium
leaves the interrupted receipt and the archive untouched (`reconciliation_not_durable`, `SYNC_FAILED`, `ok: false`), the song is not
`backed_up`, and nothing is reclaimable; once the cause is resolved the same reconciliation succeeds. A receipt that cannot be
persisted fails the job and leaves the attempt interrupted. `tests/test_backup_reconcile_integrity.py`.

**N02 capability provenance travels with the songs.** Every export (any scope or profile: published setlist, full project, unpublished
setlist, individual song, performance-only song) carries the unsupported required capabilities and the reserved metadata of every
retained build that includes its songs (`Store.capability_provenance`); the plan reports them. A restore that cannot keep them (no
whole-setlist build to attach them to, including a restore as a copy of part of the archive) is refused before any mutation, so no
misleading playable build can be made. Provenance fails closed: a retained build that may include the songs and cannot be read, or
two sources with different opaque values for one key, refuse the export or publication (`CAPABILITY_PROVENANCE`). Reserved metadata is
kept even when no capability is unsupported. Nothing is interpreted (no V4T). `tests/test_backup_capability_provenance.py`.

**N03 a restoration owns only what it created, and is admitted first.** Immutable manifests are created with `link` (never replace);
the transaction records ownership at the instant the name becomes its own and removes only that on failure; its intent names the
build only from that moment, so recovery cannot adopt or delete a pre-existing or unexplained manifest. The manifest is built and
validated, its `published` footprint is admitted and rechecked, and only then written; one catalog commit still makes the library and
the build visible together. Publication follows the same rule. `tests/test_store_restore_ownership.py`.

**N04 the reconstruction identity exists for every scope.** A receipt stores one sha256 over the export id, profile, scope, the
exported songs in order with exact revisions and closure, the exported library (songs, referenced assets with all their metadata
under their own identities, the setlist's identity, label and order), the published build (or `null`), pinned gains per asset,
required capabilities and reserved metadata. Reconciliation recomputes it from the fully verified archive's manifest and compares the
export id as well; a reordered or relabelled setlist, a different export id, or a receipt without an identity (older evidence) is
never taken for the original (`receipt_lacks_semantic_identity`). `tests/test_backup_reconcile_integrity.py`.

**N05 unknown topology is never safe to remove.** `safe_to_remove` needs a readable topology, an established identity and instance,
an unprotected device and no mount on any partition. See [MEDIA-PREPARATION](MEDIA-PREPARATION.md). `tests/test_media_removal_state.py`.

**External preparation.** Backup media is formatted on an ordinary computer and marked with `scripts/cue-mark-backup-media.py`
([MEDIA-PREPARATION](MEDIA-PREPARATION.md) "Preparing backup media outside the appliance"). `tests/test_backup_media_marking.py`.

**Status vocabulary (round 3).** *Verified software behaviour:* N01 to N05, the marking tool. *Simulated:* every medium. *Disabled
destructive functionality:* appliance-side formatting. *Outstanding hardware qualification:* Q43-13 to Q43-26 NOT RUN.

## PR 30 final remediation (independent review P01 to P04)

Same format 1 and ADRs; ADR 0042 stays **Proposed**; appliance-side formatting stays **disabled in code**. Evidence categories are not
mixed: *automated software verification* (the logic), *real temporary filesystem operations* (files, hard links, inodes),
*simulated removable media* (a directory and a fake media system), *process-termination tests* (forked children killed at the
store's own boundaries) and *platform and hardware qualification* (NOT RUN).

**P01 the archive must still be the verified archive at the completion boundary.** After finalisation (ordinary backup) or before
verification (reconciliation) the archive is *sealed*: its directory (device, inode, change time) and its manifest and completion
marker (inode, size, times, content digest), read through the anchored volume without following links. After the volume
synchronisation and the media re-proof, `prove_durable` checks the seal again; a missing, replaced or rewritten archive, manifest or
marker, or a medium that is no longer the confirmed one, is `ARCHIVE_CHANGED`: no verified evidence, no removal offer, the
interrupted receipt kept for another attempt. Ordinary backup and reconciliation use the same function. Limits: this is the
boundary at completion, not monitoring; chunk content is verified once, in full, before the seal and is not re-hashed afterwards;
another computer can delete or alter a backup later; a replacement that reproduces inode, change time and content digest is
out of reach of any software check. `tests/test_backup_completion_boundary.py`.

**P02 ownership survives process death.** A manifest is created by hard-linking a staged file whose name stays in the transaction's
own staging directory (`staging/<txn>/build-<id>.json`). Recovery removes a manifest only if that staged link and the final name are
the same inode (`fsio.same_file`); an intent that merely names the destination, an absent catalog record or a filename prove
nothing. Without the proof the file is kept, reported as `UNEXPLAINED_MANIFEST`, stays in accounting and is never removed
automatically; an operator or maintenance step resolves it. Publication and atomic restoration follow the same rule.
`tests/test_store_recovery_ownership.py`.

**P03 external marking is bound to the held volume** (see [MEDIA-PREPARATION](MEDIA-PREPARATION.md)); Windows uses the documented
manual procedure. `tests/test_backup_media_marking.py`.

**P04 deterministic host observations.** The tool takes its observations of the system, home, working, interpreter and tool volumes
and of the mount-root check from one injectable object; tests state them explicitly and cover matching and non-matching identities.

### Last round (P01 payload closure, P02 rollback ownership)

**Backup completion.** A backup is not verified until its complete dependency closure has been verified and the completion boundary
has established durability and the continued presence and identity of the verified archive material. The seal now also covers the
whole payload tree: `assets/`, every nested directory and every chunk file (kind, device, inode, size, modification and change
time, expected relative path), read without following links. For a backup the baseline is taken immediately BEFORE the chunk
verification and compared after the sync and the media re-proof, so a chunk that changed after it was verified cannot be accepted
by a baseline taken later; for reconciliation the same baseline precedes the full verification. A removed, truncated, replaced
(even with identical bytes), rewritten or added chunk, or a removed or replaced nested or top directory, is `ARCHIVE_CHANGED`: no
receipt is verified, no song is backed up, no removal is offered, local material is intact and the interrupted receipt stays
retryable. Ordinary backup and reconciliation share one function. Cost: one `lstat` per payload entry, no second read of audio.
Limits: metadata, not content; an in-place rewrite that restores size and modification time still moves the change time, but a
filesystem with coarse or unreliable change times, or a writer able to forge them, is out of reach; this is the completion
boundary, not monitoring, and later external deletion or damage is found by the next full validation. Incomplete, uncertain or
interrupted attempts never establish reclamation authority.

**Transaction ownership.** Automatic cleanup never removes a file whose current identity cannot be established as
transaction-owned. One helper (`Store._rollback_manifest`) serves restoration rollback, publication rollback and restart recovery,
and runs before the transaction's staging is removed: the manifest goes only if its staged link and the file now at the destination
are the same inode. A pathname, a remembered creation, an intent naming the destination or absence from the catalog prove nothing.
Otherwise the file is preserved, reported by `verify()` as `UNEXPLAINED_MANIFEST`, stays in storage accounting (`published`), keeps
its identity occupied (`BUILD_EXISTS`), and the committed catalog and selection are untouched; another identity succeeds. No new
registry, schema or protocol. Limit: a writer that hard-links to the very inode is indistinguishable from the transaction.
Evidence: automated software verification with real temporary files and inode replacement (`tests/test_store_rollback_ownership.py`,
`tests/test_backup_completion_boundary.py`) plus the forked-process termination tests; nothing here is hardware evidence.

## Limits and honest gaps

* Reserved capability metadata and pinned gains are carried in the archive, restored with the build and preserved by the store;
  nothing interprets them (V4T; the persistence format is decided in Accepted ADR 0043 but nothing is implemented, and V4.3 behaviour and format 1 are unchanged).
* The deployed appliance wires no backup service (the controller capability is simulation-only, ADR 0023); the privileged helper
  and its systemd socket unit are described in ADR 0042 and not installed.
* A prepared stick must be mounted by the existing USB handling before a backup can resolve it (`NOT_MOUNTED` otherwise).
* The anchoring, `renameat2` and `syncfs` behaviour is tested against simulated volumes (directories) and a faked mount check; the
  real kernel behaviour on a removable exFAT volume is qualification Q43-13 to Q43-16, NOT RUN.
* The idle check of a running transaction is advisory between the plan and the first write; the store re-checks protection itself.

## Timing-aware archives (format 2; V4T-T5, software evidence only)

An archive is written at the **lowest compatible format** that can represent the complete export faithfully: format 2 only when the exported content depends on timing knowledge (timing records, published pins or a Full coverage scope) **or when a published performance's own capability semantics differ from what the archive as a whole requires** (PR 39 F13: a Full archive of a historical build that also carries a later retained revision needing another capability states the two scopes separately; a store that cannot write format 2 refuses that export before writing, `PERFORMANCE_SEMANTICS_UNREPRESENTABLE`, and a Performance export of the same build stays format 1); a timing-independent export, including one from a store that has crossed the timing transition, is the unchanged V4.3 format 1 archive, and the frozen V4.3 reader refuses a format 2 archive as unsupported without altering it. Format 2 adds the `timing` block, the `coverage` block and `capabilities.stated` to the manifest; the timing documents travel as ordinary content-addressed assets. The `COMPLETE` marker and the read-back contract are unchanged, and the writer additionally reads the written timing documents back.

* **Performance** archives carry exactly the immutable published performance (its pins and the pinned revisions' documents; no observations, candidates or working associations). **Full** archives carry the complete selected editable and approved material and declare the playback **coverage scope** separately from pins; a Full archive of songs never creates, adopts or activates a build, and receipts are never combined to manufacture complete coverage.
* **Capability provenance**: `stated` (explicit or inherited names) is kept apart from names derived from real timing dependencies; `adaptive_timing` is derived, never stated by the system.
* **Restore**: a destination whose store has not crossed the timing transition refuses the timing songs (`TIMING_NOT_ENABLED`) and restores the independent songs; it never enables timing. A format 2 destination restores songs, timing records, documents and the optional inactive build in one atomic commit. An existing equal revision identity is never overwritten: the copy receives a new logical identity (content is still stored once). A song whose timing documents cannot be restored faithfully (`TIMING_DOCUMENT_INVALID`, `TIMING_UNSUPPORTED`, `TIMING_ASSOCIATION_UNRECONSTRUCTABLE`) is refused as a unit; a historical cue association is preserved as stale and inactive. Restore never starts audio, changes active or previous, approves, promotes or activates anything; the missing `adaptive_timing` capability is reported.
* **Reconciliation** settles an interrupted attempt only when the archive reproduces the whole reconstruction identity (records, pins, associations, coverage scope, capability provenance); matching audio alone is never enough.
* **Grouping**: `plan_backup_groups` plans a Full setlist backup that does not fit one archive as closure-aware first-fit groups; an individually oversized song is named and in no group; an immutable performance is never split. Insufficient space is refused before anything is written.

Not run: real USB media, FAT32/exFAT allocation, power loss and ENOSPC on the appliance (A21, A22, A42, A46), clean-appliance restore (A117). Retention presentation and timing-aware reclamation are delivered by T6 (software only).

### PR 39 review remediation (F01 to F05)

- **Verified is not recoverable; provenance is bound (D-T5-5, second remediation).** Capability provenance is kept per song, independently of any build, and a restored historical build keeps its own approved requirements and reserved metadata. A **Full** archive carries per-song provenance (`capabilities.songs`) and so is recoverable and covers the song; a Performance archive restores only its build, and a **song-only** archive in a legacy (format 1) destination refuses the provenance (`TIMING_NOT_ENABLED`) and never transitions the store. Coverage compares what the archive carries with what applies now (`CAPABILITY_PROVENANCE_NOT_CARRIED` / `_DIFFERS`): a later build adding a capability or reserved metadata makes an older receipt stale; historical receipts are never rewritten or combined. Grouped planning, individual planning, verification, coverage and reclamation eligibility share this one contract. A working association records the structure context it was made against (D-T5-6); a legacy association without context keeps the conservative classification and a Full backup whose association cannot be reconstructed is refused at planning. Receipts are unchanged from V4.3 (format 1 evidence stays readable by the frozen reader). Provider sound-resource payloads never enter an archive (ADR 0045).
- **A restored published performance keeps its own requirements.** A Full archive records separately what restoring the whole archive needs and what the published performance inside it requires (`build.required`, `build.stated`); an unpinned build stays timing-independent after restore, a pinned one keeps `adaptive_timing`, and a derived archive requirement never becomes a stated one.
- **Capacity is allocation-aware.** Every file (each audio chunk, timing document, the manifest, the marker) is rounded up to the destination's allocation unit, plus directories and slack. The unit is what the volume reports; when it reports nothing usable the plan uses a documented 128 KiB assumption and labels it `assumed`. Real FAT32 and exFAT allocation is NOT RUN.
- **A restore plan is judged against the projected destination.** The plan runs the store's own admission rules read-only. A song the destination would refuse is listed with the reason and the binding constraint, independent songs remain restorable, and a published performance whose material cannot be admitted is reported as not recoverable. Nothing is omitted silently: the plan the operator confirms contains the reduced selection.
- **Local revision numbering.** A Performance archive carries only the pinned revisions; restored revisions are numbered locally (documents and digests unchanged) and the plan lists each one. That is not an exact reconstruction of the original revision record.


## Backup plan presentation and timing coverage (V4T-T6, software evidence only)

`inspect.backup_plan` carries a `presentation` block and, for a Full setlist that cannot be one archive or one destination, a `grouped` block with its own `presentation` (no new operation). Three situations are never conflated: a **splittable Full setlist backup** (independently valid Full backups of groups of songs; never a backup of the published performance), an **oversized individual song** (cannot fit the archive contract as one unit; named, in no group, cured only by reducing its content) and an **indivisible published performance** (cannot be split without losing its structure; no smaller selection or grouping is offered). Constraints have stable codes (`ARCHIVE_LIMIT_<DIMENSION>` at the exact accepted limits, including 8192 viable and 8193 refused digests; `DESTINATION_TOO_SMALL` with the exact shortfall; `DESTINATION_SPACE_UNKNOWN`; `DESTINATION_UNUSABLE`; `NOT_RECOVERABLE_BY_THIS_ARCHIVE`; `PERFORMANCE_CANNOT_BE_SPLIT`; `PERFORMANCE_SEMANTICS_UNREPRESENTABLE`), one binding constraint (a property of the selection before the destination) and the resolutions that can actually cure it. Free space and the allocation unit say whether they are reported, measured or assumed (conservative). Everything names what the one viability evaluator and estimator decided; nothing is averaged and nothing is written when a plan cannot be completed safely.

Timing coverage in the retention view is the one `inventory.coverage` rule, mapped: full, performance (never presented as full), partial, stale, missing, unrecoverable. A receipt taken before timing knowledge existed, a Performance receipt, a partial receipt and another song's receipt never produce a complete claim, receipts are never combined, and a successful backup never executes a removal: it can only make a separate, explicit, reviewed removal newly eligible.


## Lineage, timing-aware archival and the restore contract (V4T-T6 PR 40 remediation, software evidence only)

- **Archive format 3** is written only for a Full archive of a song whose approved-revision numbering has an explicit gap (ADR 0046): the timing block gains `lineage` (the allocation high-water mark and the removed markers without removal generations). Every other archive keeps format 1 or 2 byte for byte; a Performance archive never carries a lineage; an older reader refuses format 3 as `ARCHIVE_UNSUPPORTED_FORMAT` and never reads the numbering as ordinary. Restore keeps the numbers, markers and high-water mark of a Full archive. A clash with an existing song id is always restored as a **copy** (a new song identity), so an older archive that predates a removal never resurrects a removed revision into an existing lineage.
- **Timing-aware complete song archival (ADR 0047).** Back up a song with a Full backup (verified), review the archival (`inspect.storage_review`, disposition `archive`: `TIMING_KNOWLEDGE_NOT_COVERED_BY_FULL_BACKUP` and `TIMING_KNOWLEDGE_NOT_FAITHFULLY_RECOVERABLE` are never acknowledged away), confirm it separately, recover from the archive by the ordinary restore. The covering receipt must equal the song's current editing receipt.
- **Logical contract for management clients** (`cue/backup/presentation.py`; stable codes, messages not contractual): `inspect.restore_plan` carries `presentation` (`recovery.kind` full_song_recovery or performance_recovery, `format`, `carries_timing_records`, per song `outcome`, `refusal{code,kind}`, `associations[]`, `revision_numbering[]` with `exact_reconstruction: false`, `reduced_selection`); `inspect.backup_plan` carries `recoverability_presentation` and `NOT_RECOVERABLE_BY_THIS_ARCHIVE` constraints with per-song `CAPABILITY_PROVENANCE_NOT_CARRIED` or `_DIFFERS`; planning writes nothing. A grouped Full plan is capacity-aware (`max_songs_per_group`, `cumulative_required_bytes`, `all_groups_fit_together`; each group a separate approved backup; never fewer songs for a published performance).

## Archived identities, lineage-only songs and distinct recovery obligations (PR 40 second remediation)

- **Restore after a complete local archival.** A song identity absent from the live library may still be an archived one. The latest archival tombstone of the identity names the archive that recovered it (its export identity, kept after the receipt is compacted). That archive restores the exact archived state under the original identity; any OLDER archive is offered only as an independent copy (`ARCHIVED_SONG_NEWER_STATE_EXISTS`, or `ARCHIVED_STATE_UNPROVEN` when the tombstone cannot say), so removed revisions are never resurrected into the archived lineage. When archival history was compacted one bounded summary tombstone remains and every identity restores as a copy (`ARCHIVE_HISTORY_COMPACTED`). A genuinely clean appliance holds none of this and restores under the archive's own identities.
- **Lineage-only songs** (no timing document, only the allocation high-water mark) are carried by format 3 archives and restored; the next approval uses the next number.
- **Obligations.** Song playback, complete Full song recovery, working timing recovery, each approved revision (by Full and by Performance archive) and each published performance are different facts; a receipt records the build a Performance export carries, and only a verified archive of exactly that build proves the performance recoverable. A song-only archive, or several of them, never does.

**Unreadable or unconfirmed archival history (PR 40 final remediation, F15).** Absence of readable evidence is never proof that a song identity was unused. When any evidence document cannot be read (a damaged tombstone or summary, a stray entry, an unlistable or over-bound directory) or an archival tombstone is not confirmed durable, every song of an archive is offered only as an independent copy or skipped (`ARCHIVE_EVIDENCE_UNREADABLE`, `ARCHIVE_EVIDENCE_UNCONFIRMED`), even the archive that recovered the archival and even when an older tombstone is readable. The store re-applies the same rule at the restore commit against the evidence as it is then. Compaction summarises individual tombstones only after the summary is durable. A clean appliance (complete, empty history) restores as-is. Verification is software, simulated-medium and fault-injection only.

**Archival ledger (PR 40 integrity remediation, F17).** The identities of archived songs, and the archive that recovered each, are recorded in the catalog in the same atomic commit as the archival. Losing, replacing, recreating or quarantining evidence documents cannot make an archived identity look unused: only the archive the ledger names restores it under the original identity; every other archive is offered as an independent copy or skipped. A missing evidence directory is reported as lost evidence. The ledger is bounded (older identities are summarised and then unprovable). A store that predates the ledger is never declared complete.
