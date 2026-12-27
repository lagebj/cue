# V2 hardware and qualification dependencies

Simulated tests (fake adapters, null audio) show correctness, never hardware capability. Nothing below is qualified. "Supported" means documented evidence on the exact revision, device, cable and setlist, recorded in `docs/ACCEPTANCE.md` (or a successor record) by the operator. Agents never deploy to, reboot or play audio on the OptiPlex without operator action.

| Item | Needed by | Current state | Gate to call it supported |
|---|---|---|---|
| **Management device: ASUS ZenPad P01Z** (owner decision 2026-12-25; API 21, x86), cables | First mandatory hardware dependency of V2 (V1 status display role; the hold on V2 was lifted on 2026-12-25 with the remaining gaps accepted); also V11, A26, A27 | Hardware available. V1 display role PARTIALLY qualified on the short cable (ACCEPTANCE M8, M8b, PR 17); cable length, higher brightness, long storage and depletion not qualified | USB data and power, lifecycle and recovery recorded in ACCEPTANCE. The owner accepted the open gaps (cable length 2 to 10 m, legibility, long storage, depletion, sleeping-tablet start) on 2026-12-25 to begin development; they are **not qualified** |
| OptiPlex 9020 (Debian 13, 16 GB, 128 GB SSD) | all physical rows | M7A partial on `a37908f`: playback with iD4, spare-keyboard HID, USB import/cache, status, three offline cold boots (monitor connected) | Remaining V0 rows; per-milestone physical rows |
| USB audio interface, stereo (iD4) | USB-only workflow | Audible stereo confirmed by operator; second-interface behaviour NOT RUN | V0 rows |
| Four-output USB interface (UMC1820 retest or other); prerequisite of physical multichannel playback, not of starting V2 development | V6, composite/stereo-bus rows (A07, A11, A12, A35) | Unqualified; the earlier UMC1820 rehearsal failure is not evidence of incompatibility | I01–I04 evidence and a device profile |
| Foot pedal (three or more controls); prerequisite of pedal-dependent operation, not of starting V2 development | V0, V7, A04, A15 | Not qualified; spare keyboard only; held key at boot stalls GRUB (accepted risk) | Event codes, bounce, boot enumeration, ergonomics (P03) |
| (same hardware as the first row) ZenPad P01Z, cables, optional powered hub | V11, A26, A27 | Short cable only; longer cables not available | I12, I13 |
| Factory instrument library on the OptiPlex (free, legitimately licensed SFZ-class assets; sampler undecided) and the monitoring used for audition | V8, A56, A61, I19 | Nothing provisioned or auditioned; candidates and licences are researched only (spec §8.5.3), sampler suitability uninvestigated (I18); a temporary candidate evaluation (I19) is not yet run | Temporary operator-run candidate evaluation (I19), then, after the selecting ADR, offline provisioning on the appliance, clean audition WAVs of reference phrases at comparable levels judged by the operator and band, resource and isolation measurements (I19), recorded per instrument in ACCEPTANCE; unqualified instruments and gaps listed |
| Synthesiser engine (Surge XT primary candidate; none selected) with its presets and wavetables on the OptiPlex, and audition of the atmospheric categories | V8, V9, A79, A81, I24 | Nothing installed or measured; candidates researched only (spec §8.8.2) | Temporary operator-run candidate evaluation (I24: resource and isolation measurements), then, after the selecting ADR, offline provisioning and recovery, and operator and band audition of each category for restraint against the band, recorded in ACCEPTANCE |
| Multi-cue rehearsal session with the band (planned and exploratory capture, deferred rendering, review and audition of the result) on the rig and the configured USB interface | V7, V11, V12, A30, A93, A99, I27 | Nothing run; software contract only on fixtures | Operator-run temporary evaluation (I27) then the rehearsal in A30: capture, deferred generation, review, approval and publication, and deterministic playback of the resulting cues; physical pedal and cable-pull behaviour recorded in ACCEPTANCE |
| Explicit stereo audition on a stereo-only USB interface (for example the Audient iD4) and authored multichannel audition on the multichannel interface | V7, V12, A103, A35, I27 | Nothing run; software contract only on simulated interface profiles | Operator-run temporary evaluation: route validation, refusal of an unqualified route, stereo composite preview level and peak behaviour, no live monitoring, published routing and the performance selection unchanged on return; recorded in ACCEPTANCE |
| Authored creative preview through the shared scheduler (checkpoint IC1) on the physical outputs | V6, V12, A101, A35 | Nothing run; software integration is simulated only | Preview of a draft arrangement on the rig using the performance scheduling semantics, recorded in ACCEPTANCE |
| Musical acceptance of context-aware generation (harmonic strategies, silence) with the band on the rehearsal rig | V7 to V9, V12, A71 | Not run; fixtures only can show behaviour, not musical fitness | Band approval in rehearsal (spec §13.3) |
| Isolated DI sends and analog returns in the rehearsal rig | V7, A15 | Rig routing unverified | Operator verifies levels and feedback safety |
| Band, FOH, external FX on Bus B | V9, V12, A30, A31, A38 | Not available | Musician approval; sound engineer verifies levels and routing |
| Measurement rig (loopback, meter) | A07, A10, A14, GO/STOP latency targets | Not available | Method recorded with results |
| Writable USB backup device (FAT32, exFAT and ext4 targets) and a second, clean appliance or clean OptiPlex installation | V4, A42, A46, A55 | Not available; export and restore are specified only | Operator-run removal during export, capacity and file-size limit checks, and restore into a clean instance, recorded in ACCEPTANCE |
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
