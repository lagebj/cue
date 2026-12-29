# V2 hardware and qualification dependencies

Simulated tests (fake adapters, null audio) show correctness, never hardware capability. Nothing below is qualified. "Supported" means documented evidence on the exact revision, device, cable and setlist, recorded in `docs/ACCEPTANCE.md` (or a successor record) by the operator. Agents never deploy to, reboot or play audio on the OptiPlex without operator action.

| Item | Needed by | Current state | Gate to call it supported |
|---|---|---|---|
| **Management device: ASUS ZenPad P01Z** (owner decision 2026-12-25; API 21, x86), cables | First mandatory hardware dependency of V2 (V1 status display role; the hold on V2 was lifted on 2026-12-25 with the remaining gaps accepted); also V11, A26, A27 | Hardware available. V1 display role PARTIALLY qualified on the short cable (ACCEPTANCE M8, M8b, PR 17); cable length, higher brightness, long storage and depletion not qualified | USB data and power, lifecycle and recovery recorded in ACCEPTANCE. The owner accepted the open gaps (cable length 2 to 10 m, legibility, long storage, depletion, sleeping-tablet start) on 2026-12-25 to begin development; they are **not qualified** |
| OptiPlex 9020 (Debian 13, 16 GB, 128 GB SSD) | all physical rows | M7A partial on `a37908f`: playback with iD4, spare-keyboard HID, USB import/cache, status, three offline cold boots (monitor connected) | Remaining V0 rows; per-milestone physical rows |
| USB audio interface, stereo (iD4) | USB-only workflow | Audible stereo confirmed by operator; second-interface behaviour NOT RUN | V0 rows |
| Four-output USB interface (UMC1820 retest or other); prerequisite of physical multichannel playback, not of starting V2 development | V6, composite/stereo-bus rows (A07, A11, A12, A35) | Unqualified; the earlier UMC1820 rehearsal failure (no audible output, including headphones) is an **unresolved configuration or compatibility investigation**, not evidence of incompatibility. 2026-12-29: investigation tooling and runbook prepared ([PHYSICAL-PLAYBACK-RUNBOOK](PHYSICAL-PLAYBACK-RUNBOOK.md)); **I01 to I05 NOT RUN**; the interface actually connected is unknown to the software and must not be assumed | I01–I04 evidence and a device profile verified for the backend path used (operator-observed candidate records are never `Verification.PHYSICAL`) |
| Foot pedal (three or more controls); prerequisite of pedal-dependent operation, not of starting V2 development | V0, V7, A04, A15 | Not qualified; spare keyboard only; held key at boot stalls GRUB (accepted risk) | Event codes, bounce, boot enumeration, ergonomics (P03) |
| (same hardware as the first row) ZenPad P01Z, cables, optional powered hub | V11, A26, A27 | Short cable only; longer cables not available | I12, I13 |
| Factory instrument library on the OptiPlex (free, legitimately licensed SFZ-class assets; sampler undecided) and the monitoring used for audition | V8, A56, A61, I19 | Nothing provisioned or auditioned; candidates and licences are researched only (spec §8.5.3), sampler suitability uninvestigated (I18); a temporary candidate evaluation (I19) is not yet run | Temporary operator-run candidate evaluation (I19), then, after the selecting ADR, offline provisioning on the appliance, clean audition WAVs of reference phrases at comparable levels judged by the operator and band, resource and isolation measurements (I19), recorded per instrument in ACCEPTANCE; unqualified instruments and gaps listed |
| Synthesiser engine (Surge XT primary candidate; none selected) with its presets and wavetables on the OptiPlex, and audition of the atmospheric categories | V8, V9, A79, A81, I24 | Nothing installed or measured; candidates researched only (spec §8.8.2) | Temporary operator-run candidate evaluation (I24: resource and isolation measurements), then, after the selecting ADR, offline provisioning and recovery, and operator and band audition of each category for restraint against the band, recorded in ACCEPTANCE |
| Multi-cue rehearsal session with the band (planned and exploratory capture, deferred rendering, review and audition of the result) on the rig and the configured USB interface | V7, V11, V12, A30, A93, A99, I27 | Nothing run; software contract only on fixtures | Operator-run temporary evaluation (I27) then the rehearsal in A30: capture, deferred generation, review, approval and publication, and deterministic playback of the resulting cues; physical pedal and cable-pull behaviour recorded in ACCEPTANCE |
| Explicit stereo audition on a stereo-only USB interface (for example the Audient iD4) and authored multichannel audition on the multichannel interface | V7, V12, A103, A35, I27 | Nothing run; software contract only on simulated interface profiles | Operator-run temporary evaluation: route validation, refusal of an unqualified route, stereo composite preview level and peak behaviour, no live monitoring, published routing and the performance selection unchanged on return; recorded in ACCEPTANCE |
| Authored creative preview through the shared scheduler (checkpoint IC1) on the physical outputs | V6, V12, A101, A35 | Nothing run; software integration is simulated only | Preview of a draft arrangement on the rig using the performance scheduling semantics, recorded in ACCEPTANCE |
| Musical acceptance of context-aware generation (harmonic strategies, silence) with the band on the rehearsal rig | V7 to V9, V12, A71 | Not run; fixtures only can show behaviour, not musical fitness | Band approval in rehearsal (spec §13.3) |
| Isolated DI sends and analog returns in the rehearsal rig | V7, A15 | Rig routing unverified | Operator verifies levels and feedback safety |
| Rhythmic reference feed at the rehearsal rig (separate analogue send from the RME Digiface USB, TotalMix and recording architecture, Cue's return excluded) and the one-line FOH feed | V6T1, A109, A123, I36 | Not specified in the rig; nothing connected or measured | Operator and sound engineer verify channel, level, clipping margin, latency, feedback safety and no pass-through; recorded in ACCEPTANCE |
| Adaptive playback of approved stems by ear (piano, trumpet, strings, synthesisers, rhythmic atmospheres) across the band's tempo range | V6T4c, A111, A122, I34 | Nothing run; candidates unselected | Band listening on the rig or PA, per layer type |
| Worst-case CPU, single-core saturation, deadlines, xruns, thermal, RAM and swap, latency and combined headroom of adaptive and free-running layers on Bus A and Bus B with display and controller traffic, and the supported-combination list | V6T5, A119, A124, I35 | Nothing run | Temporary, operator-run OptiPlex soak recorded in ACCEPTANCE |
| The band plays and performs without a click track with Cue following (including a start before the band and reference loss) | V12, A122 | Nothing run | Dated operator-run record on the exact configuration; adaptive timing is not called supported before it |
| Clean-instance restore of a timing-dependent performance on an appliance without the qualified reference input | V4.3, V4T, V6, A117, A46 | Nothing run; software contract only on fixtures | The missing capability is exposed and the authored fallback or refusal applies; recorded in ACCEPTANCE |
| Power loss and ENOSPC during a timing commit (observation, approval, publication with a pinned revision) on the OptiPlex SSD, and storage behaviour with timing documents at the proposed bounds | V4T, A21, A22, A118 | Nothing run; killed-child and injected-ENOSPC tests on a simulated filesystem only once V4T exists | Operator-run fault injection on the appliance recorded in ACCEPTANCE; never inferred from the software tests |
| Band, FOH, external FX on Bus B | V9, V12, A30, A31, A38 | Not available | Musician approval; sound engineer verifies levels and routing |
| Measurement rig (loopback, meter) | A07, A10, A14, GO/STOP latency targets | Not available | Method recorded with results |
| Writable USB backup device (FAT32, exFAT and ext4 targets) and a second, clean appliance or clean OptiPlex installation | V4, A42, A46, A55 | Not available; export and restore are implemented and tested against SIMULATED media only. **NOT RUN:** real media discovery and hot-plug, removal during export, the 4 GiB FAT32 file limit, real exFAT preparation through the privileged helper, mount handoff to Cue, device identity of real sticks, clean-instance restore, safe-removal behaviour | Operator-run removal during export, capacity and file-size limit checks, and restore into a clean instance, recorded in ACCEPTANCE |
| Power-loss and long-duration tests | A21, A31, soak | Operator-accepted risk for V1 | Operator-run |
| V4 storage on the OptiPlex SSD: measured capacity and the 85 % / 95 % thresholds against the real filesystem, ENOSPC and power loss at each publication boundary, the real cost of fsync and directory sync (I15 evidence is from a devcontainer filesystem) | V4.1 to V4.3, A21, A22, A104 | **NOT RUN** (simulated measurements, killed child processes and injected ENOSPC on the devcontainer filesystem only; V4.2 repeats them against the real `cue/store/` code, which is still not evidence about the SSD; PR 28 adds injected EIO, ENOSPC, EROFS and EDQUOT at every file sync, rename, directory sync and cleanup boundary, which tests the software's outcome semantics, not what a power cut leaves in the page cache) (second remediation: compound failures after a confirmed commit, and restart while synchronisation still fails, with the same limitation) (final remediation: multiple outstanding intents and discovered-identity admission, same limitation; A21 and A22 remain NOT RUN) | Operator-run on the appliance, owner-authorised |
| Storage indicator and storage-management screen on the ZenPad | V11, A104, A105, A106 | **NOT RUN**; the logical contract is simulated | Operator observation on the dedicated tablet |

## Candidate engines and libraries (spec §8.9)

Hardware evidence about a *candidate* (the instrument renderer, the synthesiser engine, instrument libraries) is gathered by a **temporary, operator-run evaluation** on the OptiPlex in a scratch location outside Cue's managed storage, removed afterwards. It does not provision the candidate for production, does not change the installed Cue, the configuration, the recovery set or the V1 baseline tag, and plays no audio without the operator. Production provisioning happens only after the technology ADR selects the candidate. "Qualified" for an engine or library means the dated evidence of its listed criteria for that exact version; "supported" in the table below still means the whole configuration.

## Layers of evidence

| Layer | Satisfied by | Example |
|---|---|---|
| Contract | Accepted ADR plus automated tests on fixtures and simulated adapters | Composite scheduling on a simulated engine (V5) |
| Technology choice | Investigation evidence and an ADR | Backend selection after I01–I05 (ADR 0029) |
| Physical qualification | Dated acceptance record on the exact hardware | A07 on a four-output interface |
| Operational readiness | Owner declaration after qualification | "Supported configuration" (V12) |

A passing simulated test never implies the corresponding hardware row. A contract that is implemented ahead of hardware is *not* thereby qualified, and no hardware row blocks a contract (enforced for the roadmap and register by `tests/test_v2_features.py`).

## Evidence rules

1. A feature scenario tagged `@status:hardware` is satisfied only by a dated acceptance record, never by `unittest`; `@requires-hardware` marks software scenarios whose physical behaviour is still open.
2. Discovery is not proof of sound: report "discovered", "channel mapping verified" and "output proven" separately (spec §7.1).
3. Record revision, kernel, device identity, cable, configuration and setlist with each result; keep unverified rows as NOT RUN.
4. No real audio, deployment or reboot without operator authorisation; test signals on an interface are operator-authorised.

## V4.3 physical checklist (every row NOT RUN)

Nothing in this list has been performed. A simulated test is never a pass. Record date, device, filesystem, procedure and result when run.

| # | Procedure | Result |
|---|---|---|
| Q43-1 | Insert and remove each candidate stick; discovery lists it by opaque identity only; nothing is mounted writable, formatted or imported | NOT RUN |
| Q43-2 | Identity stability across hot-plug, a different port and a reboot; two identical sticks are distinguishable or refused | NOT RUN |
| Q43-3 | The boot SSD, the setlist stick and a mounted device are never offered for preparation (inserted in every combination) | NOT RUN |
| Q43-4 | Prepare a spare stick (exFAT, `CUE_BACKUP`, marker) through the installed helper; verify; remove it during preparation and confirm it reads `interrupted` or `failed`, never ready | NOT RUN |
| Q43-5 | Mount handoff: a prepared stick becomes a backup target through the existing USB handling; the setlist stick is never one | NOT RUN |
| Q43-6 | Back up a realistic setlist (Performance and Full) to exFAT, ext4 and FAT32 (4 GiB file limit with a larger asset); verify the archive from a second machine | NOT RUN |
| Q43-7 | Remove the stick during export (A46): local content intact, attempt interrupted, no eligibility, partial archive visibly incomplete | NOT RUN |
| Q43-8 | Power loss during export and during restore; recovery on restart (A21, A22) | NOT RUN |
| Q43-9 | Clean-instance restore on a second appliance (A42); restored material is not active; activate and play it deliberately | NOT RUN |
| Q43-10 | Archive a backed-up song and reclaim; verify the freed bytes against the real filesystem; restore it again | NOT RUN |
| Q43-11 | Throughput and thermal behaviour of a multi-GiB backup; no interference with a concurrent GO in PERFORMANCE (backup is refused there) | NOT RUN |
| Q43-12 | The ZenPad storage and backup screens (V11) | NOT RUN |
| Q43-13 | Unplug and remount a real backup stick during an export; confirm no byte reaches the appliance SSD and the held-volume check fires (PR 30 F04) | NOT RUN |
| Q43-14 | `renameat2(RENAME_NOREPLACE)` and `syncfs` on exFAT, ext4 and FAT32 sticks; a pre-existing archive name is never replaced | NOT RUN |
| Q43-15 | A read-only medium (write-protected stick) is offered as a restore source and refused as a backup destination | NOT RUN |
| Q43-16 | `media.release` reports `synchronised` (never `safe_to_remove`) while mounted and `safe_to_remove` only once unmounted; pull the stick immediately after and verify the archive from a second machine (R06) | NOT RUN |
| Q43-17 | Responsiveness: GO/STOP and status stay prompt during a multi-GiB backup to a slow stick and while a stick is being unplugged | NOT RUN |
| Q43-18 | Helper kernel binding: which of `mkfs.exfat`, `mount`, `fsck.exfat` re-open their by-diskseq node by path and whether a replacement can win that window (media Q14, designated expendable sticks only; R02) | NOT RUN |
| Q43-19 | The retained descriptor keeps the disk's kernel minor reserved against a replacement on this kernel (media Q15; R02) | NOT RUN |
| Q43-20 | The in-process MBR (type 0x07, LBA 2048) and the created exFAT volume are accepted by the target operating systems and `fsck.exfat` (media Q16; R02) | NOT RUN |
| Q43-21 | The helper's private mountpoint and anchored marker write cannot be substituted between mount and write (media Q17; R02) | NOT RUN |
| Q43-22 | Gate review: `QUALIFICATION` may become non-`None` only after Q11 and Q43-18 to Q43-21 pass; ADR 0042 acceptance is separate (R02) | NOT RUN |
| Q43-23 | A restricted release capability (if one is ever added) unmounts exactly the confirmed volume and refuses a replaced or busy one (R06) | NOT RUN |
| Q43-24 | A stick formatted exFAT `CUE_BACKUP` on Windows and on macOS, marked with `scripts/cue-mark-backup-media.py` (macOS) or by hand with `--print-marker` (Windows) is recognised as prepared backup media on the appliance and accepts a backup and a restore (N-round external workflow) | NOT RUN |
| Q43-25 | The marking tool refuses a real Cue playback stick, the system volume and a non-root folder on macOS and Linux, and refuses to write on Windows | NOT RUN |
| Q43-26 | After a real backup the appliance reports `synchronised` (not `safe_to_remove`) while mounted and `safe_to_remove` only after the operator unmounts it; a hot-unplug of a mounted unreadable device never reports safe | NOT RUN |
| Q43-27 | On a real stick: removing the archive from another computer between the end of verification and the end of the backup yields `ARCHIVE_CHANGED`, no verified receipt; directory identity (inode, change time) behaves as the seal assumes on exFAT, FAT32 and ext4 (P01) | NOT RUN |

**V4T-T5 (software only).** Format 2 export, verification, reconciliation and restore are exercised by `tests/test_archive_timing_roundtrip.py`, `test_archive_timing_adversarial.py`, `test_backup_timing_restore.py`, `test_backup_timing_reconcile.py` and `test_archive_timing_admission.py` on real temporary files with a simulated medium and injected faults. **NOT RUN** (physical evidence): power loss and ENOSPC on the OptiPlex SSD (A21, A22), real FAT32 and exFAT allocation (A42, A46), clean-appliance real-USB restore and restore without the qualified reference input (A46, A117), multi-session rehearsal accumulation (I34), concert readiness. The PR 39 remediation adds `tests/test_t5_remediation_capabilities.py`, `test_t5_remediation_associations.py`, `test_t5_remediation_capacity.py` (simulated allocation units of 4, 32, 64, 128 KiB and 1 MiB: **simulation, not FAT32 or exFAT qualification**), `test_t5_remediation_restore_admission.py` and `test_t5_remediation_decisions.py`; the physical items above stay NOT RUN.
