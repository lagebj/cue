# Backup, restoration and storage reclamation (V4.3)

Status: **software implemented and simulation-tested; no hardware evidence.** Everything below is exercised with real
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
material, and the plan says so. Required capabilities are derived from content (`legacy_cue` is playable today; composite
scheduling, sustained layers and bus routing are stored and reported but are unplayable until the later playback milestones); a
newer format is refused with `ARCHIVE_UNSUPPORTED_FORMAT` and an update message; unknown reserved capability metadata is
preserved in the archive and reported, never interpreted or silently dropped (it is not persisted locally by this release).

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
it and nothing changed since; otherwise the state is `unknown`.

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

## Limits and honest gaps

* Reserved capability metadata and pinned gains are carried in the archive, restored with the build and preserved by the store;
  nothing interprets them (no timing schema is selected: V4T).
* The deployed appliance wires no backup service (the controller capability is simulation-only, ADR 0023); the privileged helper
  and its systemd socket unit are described in ADR 0042 and not installed.
* A prepared stick must be mounted by the existing USB handling before a backup can resolve it (`NOT_MOUNTED` otherwise).
* The anchoring, `renameat2` and `syncfs` behaviour is tested against simulated volumes (directories) and a faked mount check; the
  real kernel behaviour on a removable exFAT volume is qualification Q43-13 to Q43-16, NOT RUN.
* The idle check of a running transaction is advisory between the plan and the first write; the store re-checks protection itself.
