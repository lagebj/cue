# ADR 0044: Two independent storage domains, an authoritative performance filesystem and an optional creative filesystem

Status: Accepted (owner, 2026-12-28: product decisions D01 to D10 below; owner, 2026-12-28, PR 34 review: implementation decisions I1 to I9 below, including the initial 10 GiB creative reserve). Still **Proposed** (not accepted by this record): the promotion protocol and its on-disk records, the operator wording and layout of the storage screen, whether a same-appliance recovery copy is offered, and the per-category ceilings of creative categories (none is set).

Proposal reference: P27 (see [V2-DECISIONS](../V2-DECISIONS.md)). Specification: [creative-performance-appliance](../specs/creative-performance-appliance.md), §11.7. Operational detail: [STORAGE](../STORAGE.md), [APPLIANCE-STORAGE](../APPLIANCE-STORAGE.md).

Depends on: ADR 0007, ADR 0020, ADR 0031, ADR 0036, ADR 0037

Dependency classes (spec §15.4). **Normative acceptance dependencies:** the line above, all Accepted. **Coordinates with, not an acceptance dependency:** ADR 0043 (timing documents stay in the one authoritative store; this ADR changes none of its decisions, limits or T0 evidence); ADR 0025 and ADR 0033 (workload isolation and instrument libraries, both unchanged; neither is implemented here). **Implementation prerequisites:** none for the software foundation; the secondary SSD must be provisioned on the appliance (owner-authorised, executed by the owner or an authorised maintenance session).

## Decision scope

Whether and how a second internal SSD is used: which kinds of data live on which filesystem, what is guaranteed when the second filesystem is absent, how storage is accounted and admitted per filesystem, and what a future promotion of creative material into performance storage must guarantee. **Not decided:** the promotion implementation, any cross-filesystem durable transaction, instrument/synthesis/AI engines or models, workload isolation (CPU, memory, I/O), a recovery or bootable clone, and the Android UI.

## Context (verified, not assumed)

- The appliance had one 128 GB SSD (measured 119.2 GiB, root ext4 110 GiB, EFI, swap). Every storage contract so far (ADR 0007, 0020, 0036, 0043) assumes **one filesystem, one measured capacity and one reserve**: `cue/storage/policy.py` samples one path, `Policy` has one `reserve_bytes`, `Ledger` is one in-memory authority, and `cue/store/shared.py` states that two ledgers over one filesystem would each believe they own the reserve.
- A second 256 GB SSD (measured 238.5 GiB, SATA) was installed. It was **not blank**: it carried a DOS partition table with one LVM2 physical-volume partition. It is not mounted, held or used by the system.
- The store (`catalog.json`, `selection.json`, `objects/`, builds, staging) relies on same-filesystem atomic rename and hard-link semantics for its single commit boundary. A second filesystem cannot take part in that boundary.
- The deployed runtime does not open a store and has no V2 dependency of ordinary playback.

## Decisions (owner, 2026-12-28)

- **D01** Primary and secondary SSDs are independent filesystems.
- **D02** No RAID, filesystem spanning, storage pooling or combined LVM volume across them.
- **D03** Secondary storage is optional. Its absence, failure or exhaustion never prevents ordinary performance.
- **D04** Every dependency of a published performance is on primary storage.
- **D05** Creative material may be processed and prepared on secondary storage.
- **D06** Publishing creative material needs controlled, verified promotion into performance storage.
- **D07** Storage accounting, admission, warnings and reserves respect actual filesystem boundaries.
- **D08** Musical material stays operator-managed; disposable technical material stays appliance-managed.
- **D09** The single-SSD configuration remains supported and unchanged.
- **D10** A same-appliance recovery copy is supplemental and never replaces a verified removable-media backup.

## Architecture

**Logical domains.** `performance` and `creative`. Physical names (`/dev/sdX`, model, serial) are never application identifiers; the creative filesystem is identified by its **ext4 filesystem UUID**, configured in the separate optional YAML file `/etc/cue/storage.yaml` (`creative:`; validated; read by `cue/storage_host.py`; see [CONFIGURATION-CONTRACT](../CONFIGURATION-CONTRACT.md)). `/etc/cue/config.yaml` and `cue/config.py` gain no storage setting (an existing V1 guardrail, and an older runtime would refuse an unknown key), the same separation as the display adapter's `display.yaml`.

**Performance domain (unchanged).** Debian, the Cue installation and configuration, the USB playback cache, the authoritative durable store (catalog, selection, objects, builds, staging, canonical timing observations, candidates and approved revisions for V4T), backup receipts, bounded logs. Nothing moves, no symlink or bind mount enters the store, and the performance startup path has no dependency on the creative domain.

**Creative domain (optional).** Mounted at `/srv/cue/creative`. Three logical areas, none installed or populated by this ADR: `durable/` (operator-retained unpublished creative material, captures, takes, editable arrangements: **never disposable merely because it is here**), `resources/` (reinstallable instrument, SF2/SFZ, synthesis and model resources), `disposable/` (renders, model caches, analysis scratch: appliance-managed). Categories: `creative_working`, `instruments`, `synthesis`, `models`, `temporary`. The accepted category ceilings are unchanged (none is raised because more capacity exists).

**Accounting and admission (implemented foundation: `cue/storage/domains.py`, simulated tests; not wired into any runtime).** There is **one** admission policy (the existing `Policy`, `Sampler` and `Ledger`), **one accounting authority per physical filesystem** (`Authority`: ledger, sampler, writers mutex) and **one category registry** (the registered `Policy`; ids, labels, ownership, ceilings and item ceilings are used as registered, never replaced by defaults). The performance authority is, by composition, the existing `cue.store.shared.SharedStorage` ledger, sampler and writers mutex (`Authority.from_shared`): `StorageDomains` never creates a second ledger on that filesystem, and usage collection, managed-usage sources and physical-writer serialisation stay with each authority's owner. Only the creative filesystem has its own authority. A request names its domain and is judged against the filesystem its allocations land on: free space in one domain never satisfies the other, and nothing is ever rerouted. **Placement is not accounting:** per category, `Placement.new` says where NEW material may be directed (creative working material, instruments, synthesis assets and models: creative; published, created and USB-cache material: performance; temporary: either) and `retained` where existing material may reside and be maintained, so retained drafts already in the primary store stay accounted and manageable there (`retained=True`) while instruments, synthesis assets and models never spill onto primary storage; a future category such as the V4T timing category is registered with `Policy.with_category` plus a `Placement` on performance and needs no second ledger. A category ceiling is enforced per accounting authority (a category placed on both filesystems is bounded separately on each; there is no combined cap). A reservation is a thin `Reservation` handle bound for life to the ledger that created it (with its authority name, device and mount generation); settlement (`recheck`, `expand`, `commit`, `release`) always reaches that ledger, so unmounting, remounting, substitution or a routing change can never make it disappear, migrate or settle against another ledger, and an unknown residue is accounted conservatively through the existing ledger rules. `admit_many` takes domains in the fixed order (performance, creative), is all-or-none, rolls back exactly the reservations it acquired and does so on an exception too. The existing primary reserve is kept; the creative reserve is independent, **initially 10 GiB** (default, configurable, at least 1 GiB). 85 % LOW and 95 % CRITICAL apply to each filesystem separately, reserve first; health warnings stay distinct from admission decisions and are never modal.

**No automatic fallback; explicit shared storage (I3).** Routing is fixed when the object is built. An independent creative domain always uses its own authority: when its filesystem is absent, not a mount point, substituted or unmeasurable the domain is `absent` or `unsafe` and creative requests refuse; creative work never falls back to primary storage, and an absent optional SSD is not a configuration change. A deliberately `shared` creative path (an explicit single-filesystem configuration, for development or a single disk) is the performance authority for ever (one reserve, one ledger, one reading, no double counting); if that path stops being on the performance filesystem the domain becomes unsafe and never turns independent.

**Identity-bound measurement (I4).** The creative reading comes from one open directory: identity (device, whether the path is a mount root, filesystem UUID) and capacity are taken from the same descriptor, and the path is re-checked afterwards (`cue.storage_host.HostProbes.measure`); a failure of any step removes the reading. State and reading are published together, ordered by the sampler's logical counter, so a delayed collector never restores an older state or capacity. If the primary filesystem's identity cannot be established, creative storage is `unsafe` (independence is never assumed). **A fresh reading is not permission to write:** a mount can vanish after it was taken. A future creative writer must revalidate the destination identity and `Reservation.recheck` at its write boundaries and treat ENOSPC and ESTALE as normal failures; this ADR claims no physical write safety beyond that contract.

**Identity and absent-disk safety.** The mount is `UUID=`-based with `nofail` and bounded device and mount timeouts, so a missing disk neither enters emergency mode nor delays boot beyond the bound; Cue Core has no dependency on it. The empty mount-point directory on the primary filesystem is made immutable (`chattr +i`), so nothing can write into the primary filesystem through the creative path while the mount is absent. A different filesystem at the path is refused by identity. Provisioning: `deployment/storage/provision_creative_ssd.py` is a sequence of discover, validate, plan, refuse, apply, verify, configure and final check; every safety fact must be positively established (an unknown fact refuses), the disk is identified by exact serial, model, size and ATA topology and by device numbers rather than `/dev` names, all checks precede the first destructive command and are repeated immediately before it, ownership and directories are only written through a descriptor whose device was verified, fstab is changed only by a validated, backed-up, atomic replacement that leaves unrelated lines untouched, and there is **no reformat option**: an existing `CUE-CREATIVE` filesystem is reported and can only be repaired non-destructively (`--repair`).

**Operator contract.** Storage is shown as **Performance storage** and **Creative storage**, each with used percentage, available capacity and health or availability, plus songs and cues, creative sessions, instrument libraries, AI resources, and backup and export. A combined percentage is never the sole indicator; unavailable creative storage is "unavailable". Nothing is a mandatory dialog and the existing status protocol and deployed ZenPad application are unchanged: any future controller field is an additive, capability-gated change under the existing compatibility mechanism.

**Retention and backup.** Ownership rules are unchanged (spec §11.6): abandoned staging, incomplete writes, disposable renders, disposable analysis, obsolete cache generations and bounded logs are appliance-managed; retained songs and cues, unpublished retained creative material, captures, takes, editable arrangements, approved revisions and installed instrument resources are operator-managed; nothing musical is deleted by age, recency or disk pressure. A same-appliance recovery copy (D10) is never a backup: it carries no external-media receipt and cannot satisfy coverage. The USB backup, export, receipt, archival, restoration and post-backup removal contracts are unchanged. Neither internal SSD can be selected by USB import, formatting or export: discovery requires USB transport (`cue/usb.py`), media preparation refuses non-USB, internal, LVM, holder, swap and system-mount devices (`cue/media/model.py`); both are tested against the creative SSD.

**Future promotion contract (not implemented; planned).** Moving creative material to performance storage must: keep stable musical and content identities (content digest); admit against **both** filesystems before any byte is written (`StorageDomains.admit_many`: every affected filesystem is reserved or none); stage inside the destination filesystem (never a cross-filesystem rename); copy then verify content by digest; commit durably through the existing single store transaction on the destination only; leave publication and activation independent of promotion; recover an interrupted promotion by re-verifying and either completing or discarding destination staging, with the source untouched; account duplicate content as physical copies per filesystem; count backup coverage only against the destination's verified records; protect the source while promotion is incomplete; and **never delete source material because a copy reported success**: removal is a separate, explicit, operator-authorised, revalidated action. If the creative SSD is absent, promotion and creative work refuse, and everything already published is unaffected. No cross-filesystem durable-store transaction is introduced: retained musical material that the store already holds stays in the store, and relocating any of it to the creative domain is a future step that would first need this contract implemented and reviewed.

**Performance isolation.** No storage-management operation runs on GO, STOP, navigation, HID, playback control or performance scheduling: probes and measurements belong to a collector. No rendering, disk scanning, backup, model loading or analysis occurs in PERFORMANCE. A separate disk is **not** CPU, memory or I/O isolation; those remain the subject of ADR 0025 and its qualification. Secondary storage failure must not restart Cue Core; adaptive timing and other future capabilities remain unqualified.

## Implementation decisions (owner, 2026-12-28, PR 34 review)

- **I1** ext4 remains the secondary filesystem and `/srv/cue/creative` the mount point.
- **I2** The initial creative reserve is 10 GiB, independently configurable (`reserve_bytes`, at least 1 GiB); the primary reserve is unchanged.
- **I3** Automatic fallback from secondary to primary storage is prohibited; explicit single-filesystem (`shared`) configurations remain supported and are stable configurations, not fallbacks.
- **I4** Measurements are bound to the filesystem identity that was measured; reservations are bound to the accounting authority that created them.
- **I5** The three creative areas (`durable`, `resources`, `disposable`) are retained.
- **I6** The provisioning tool has no reformat option.
- **I7** Canonical timing documents stay on primary storage; V4T T2 is unaffected and not started; ADR 0043's limits and single commit boundary are unchanged.
- **I8** No cross-filesystem durable-store transaction is introduced; no existing retained musical material is relocated.
- **I9** Each filesystem has one accounting authority; the existing shared store authority is composed, not duplicated.

## Alternatives considered

- *LVM, RAID or pooling across both SSDs:* rejected (D02): couples failure domains and puts performance data behind a volume that can be incomplete.
- *Move the store or cache to the larger disk:* rejected (D04): the performance path would depend on an optional disk.
- *Symlinks or bind mounts into the store:* rejected: they break same-filesystem atomic rename, the retention graph and byte-for-byte verification.
- *Cross-filesystem durable-store transactions now:* rejected: no benefit before creative work exists, and it is the riskiest change to the commit boundary.
- *Clone the OS to the second SSD as recovery:* out of scope; not a backup (D10).

## Failure modes

| Failure | Behaviour |
|---|---|
| Creative SSD absent at boot | Boot is normal (`nofail`, bounded timeouts); creative domain `absent`; performance unaffected. |
| Creative SSD disappears while running | Next collector pass marks it unavailable and removes its reading; creative admission refuses; existing reservations stay on the creative ledger and settle there; no restart of Cue Core. |
| Another filesystem mounted there | Refused by UUID (`IDENTITY_MISMATCH`). |
| Mount absent | Writes through the path fail (immutable empty directory); never reach the primary filesystem. |
| Creative full | Creative admission refuses at its own reserve; performance unaffected. |
| Performance full | Performance admission refuses; creative work may continue but cannot publish. |
| Measurement stale or failed | `UNKNOWN`, never healthy and never permission to write. |

## Consequences

- V4T T2 is **not** started and nothing here pre-empts it: the timing category is registered with the existing `Policy.with_category` plus a performance `Placement` (exercised on a stand-in category in the tests), needs no separate timing ledger, and leaves the T0 limits and ADR 0043's single commit boundary unchanged. When started, timing documents, catalog format 2 and the timing category are performance-domain; the T0 limits and ADR 0043's single commit boundary hold, and admission must name the performance domain.
- Retention roots, GC and backup viability remain single-store concerns; the backup viability evaluator must continue to read only performance storage for pinned dependencies.
- Operator storage views gain a second, independently warned domain (planned scenarios).
- Documentation no longer assumes one 128 GiB disk, and the single-SSD configuration is preserved.

## Acceptance gates

Software: the domain, configuration and failure tests of `tests/test_storage_domains.py` and the existing suites. Hardware (separate evidence, [ACCEPTANCE](../ACCEPTANCE.md)): provisioning, mount, identity and permissions, capacity, Cue operation and playback with the disk present, boot with it present, controlled degradation, and trim. Power-loss and ENOSPC behaviour of the new filesystem is **not run**.

## Explicitly not decided

The promotion protocol's on-disk records; any relocation of retained records to the creative domain; creative category ceilings; operator wording and layout of the storage screen; whether a same-appliance recovery copy is offered and in what format; workload isolation mechanics.
