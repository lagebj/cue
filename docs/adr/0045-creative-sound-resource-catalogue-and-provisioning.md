# ADR 0045: Creative sound-resource catalogue, source-based provisioning and management

Status: Accepted as a **contract** (owner decisions CR-01 to CR-08, 2026-12-29). The catalogue data, the validator, the lifecycle and management service, the secure archive validator and the 50 GiB category ceiling are implemented and tested with synthetic fixtures. **No engine is selected, no resource is acquired, installed, licence-verified, qualified or available, and no appliance operation was performed.** This ADR extends ADR 0033 (which stays Proposed for the parts it leaves open) and ADR 0044; it supersedes only the earlier "initial configurable ceiling 10 GiB" figure of ADR 0033.

Source of the content: the owner's catalogue document (kept outside the repository as working material), transcribed into `resources/catalogue/*.yaml`. The YAML is the machine-consumable source; nothing depends on the working copy.

## Owner decisions

| ID | Decision |
|---|---|
| CR-01 | The initial catalogue contains every concrete named candidate; no priority batches. Inclusion is not installed, licensed, supported or selectable. |
| CR-02 | Source-based acquisition only. No third-party payload in Git, releases, devcontainers, CI, installers or archives. |
| CR-03 | Only legitimately free editions. No paid edition, trial, circumvented login or licence. Reviewed candidate, verified acquisition, commercial use, redistribution, shared use, modification and model training are **separate facts**. |
| CR-04 | The downloaded sound-resource ceiling is **50 GiB = 53,687,091,200 bytes** (was 10 GiB): a maximum, never a preallocation. The creative filesystem reserve (10 GiB, ADR 0044) is distinct and unchanged. Renderer binaries and AI models keep separate accounting. Creative SSD only, no fallback. |
| CR-05 | No additional custom library: the band's own audio uses the ordinary USB import. |
| CR-06 | Meaningful musical display names and descriptions come first; upstream names are provenance and searchable aliases. |
| CR-07 | MANAGEMENT mode can inspect, enable and disable individual sources and provider packages; reversible and non-destructive. |
| CR-08 | Approved and published playback never depends on a provider package, a renderer, the network or the creative disk. |

## Decisions

1. **Two entry kinds.** A *provider package* is the acquisition and installation unit (stored once); a *sound source* is one selectable capability a package provides. Unknown facts are the literal `unknown`; recommended defaults are labelled proposals; nothing is verified by authoring (`verified_for_exact_artifact` is always false in the catalogue).
2. **Catalogue, not engine.** Every package lists engine *candidates* and `selected: null`. sfizz, FluidSynth, Sforzando, Decent Sampler, Surge XT and RipplerX are investigation, compatibility or native candidates; the proprietary-sampler-as-requirement is recorded as rejected. Selecting an engine needs its own ADR and qualification; until then no source can be effectively available.
3. **Acquisition.** Routes are `official_direct_archive`, `official_versioned_archive`, `operator_assisted_checkout`, `manual_acquisition` and `unresolved`. Only a direct route may be unattended. Credentials are never automated; no signed or session URL is stored (the validator rejects them); a locally derived digest is never a publisher digest. The appliance never fetches on startup, boot, import, rehearsal, generation, performance or maintenance; fetching belongs to a connected preparation host and an explicit transfer. This delivery contains **no fetching code**.
4. **Secure install** (`cue/resources/install.py`): ZIP adapter only (others refused honestly); content-not-HTML, size and digest checks, safe relative paths, no links, devices or executables, case and Unicode collision detection, member and ratio bounds, missing-sample detection for SFZ, bounded streaming extraction into private staging, one atomic rename, a new version never replaces in place, nothing in an archive is ever run.
5. **Storage.** The existing `instruments` category (creative domain only, ADR 0044) carries the 50 GiB ceiling (`SOUND_RESOURCE_CEILING_BYTES`); `synthesis` and `models` stay without an approved number. Peak footprint counts installed total, expansions and the largest coexisting archive; a plan reports conflicts and never raises the ceiling; lowering the ceiling below use needs explicit operator resolution and evicts nothing. Externally acquired synthesis presets and wavetables belong to this category; engine binaries and models do not. A shared sub-ceiling split is not introduced.
6. **Lifecycle.** Separate dimensions: acquisition, integrity, licence, qualification, operator enablement; **effective availability is derived** (installed, verified, licence permitted, qualified, a supported adapter, group and source enabled, creative storage healthy) with specific reasons and no force flag. Enablement is persistent (one atomic, revisioned document on the creative filesystem, never silently reset); a group switch never overwrites a child's own choice; disabling affects only future use and never rendered, approved or published audio, nor arrangement layer mute.
7. **Management** (`cue/resources/manager.py`): MANAGEMENT mode and an idle appliance for every change, expected-revision conflicts, overview (footprint, ceiling, free, reserve, reasons), filtered meaning-first lists, details, provisioning plan, uninstall preview and confirmed uninstall. It never plays or renders. **Not implemented: the controller-protocol operations, wire messages and the display screens** that would expose these; the existing matrix rows `provision_instrument` and `remove_instrument` remain `unavailable` and nothing reports a placeholder success. A later wave owns them.
8. **Backup.** Provider payloads never enter an archive. A recipe's dependency record (package identity, version, digests, adapter, licence evidence, attribution) belongs in the creative recipe; **its archive representation is not implemented here** and creative dependency export remains subject to ADR 0031/0037; approved audio restores without any provider package.
9. **Creative profiles** are editable, versioned, non-hardcoded recipes referencing catalogue sources (no key, tempo or protected work; no silent substitution).

## Consequences

The catalogue is a compatibility surface for recipes. Qualification evidence, engine choice, real acquisition, the display and protocol integration, and recipe dependency archiving remain to be done, each by an explicit later step. See [RESOURCE-CATALOGUE](../RESOURCE-CATALOGUE.md).
