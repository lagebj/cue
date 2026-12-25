# ADR 0033: Treat sampled instruments and synthesis profiles as managed factory assets described by engine-independent catalogues and provisioned explicitly offline

Status: Proposed (V2; owner approval required). Nothing implemented.

Proposal reference: P15, P18 (spec §8.5, §8.8, §11.1). Specification: [creative-performance-appliance](../specs/creative-performance-appliance.md). Register: [V2-DECISIONS](../V2-DECISIONS.md).

Depends on: ADR 0020, ADR 0024

## Decision scope

Contract: what a **factory instrument** is, how its capabilities are declared, how it is provisioned, protected and removed, and what the creative engine may assume about it. A separate durable decision is justified because instruments are a new persistent asset class (neither USB cache, creative working data, approved audio nor AI model) with their own provisioning, licensing and protection rules, and because the contract must outlive any one sampler.

**Extended 2026-12-25 (advanced synthesis, spec §8.8):** the same contract covers synthesis profiles and managed synthesis assets. **Not decided here:** the synthesiser engine, the sampler or rendering engine, the instrument file format, the provisioning transport, the persistence schema of the catalogue and the final library list. SFZ is the *preferred initial format to investigate* and sfizz the *preferred initial headless rendering candidate to evaluate*; neither is selected, and recording either as a decision needs I18, I19 and a later technology ADR with owner approval.

## Context

The specification so far named a synthesis-led palette with "a sampled keyboard or bell" as an example. The owner has directed that sampled acoustic instruments are first-class sources of sound quality suitable for rehearsal, recording and eventual live use, using only freely available, legitimately licensed assets, with trumpet as an explicit core requirement. ADR 0020 proposed one shared 8 GiB allowance for "models and instruments"; that is superseded in the specification by separate budgets (below). Conflict C09 (AGENTS.md "keep audio processing external") still needs an owner decision per capability; this ADR does not lift it.

## Proposal

- **Sampled instruments are first-class creative sources** alongside synthesisers, sample-based textures, processed captured audio, hybrids and non-tonal sources. The recipe schema addresses all of them through one **instrument definition** concept; sampled instruments are not an extension of a synthesis-only model.
- **Free-only factory library.** Only freely available, legitimately licensed assets are provisioned. No paid library, subscription, commercial trial or time-limited instrument is a prerequisite of V2. Commercial instruments may be recorded as non-binding quality-upgrade candidates and are never purchased or depended on. No online licence check, cloud service, Wine or proprietary sampler or desktop environment is required.
- **Engine-independent capability catalogue.** A versioned catalogue describes each instrument logically (not a persistence schema): stable identity; display name and family; library source and version; licence, attribution and provenance; asset integrity information; installed footprint; availability and qualification status; supported note range; supported articulations; velocity and expression capabilities; sustain, looping and release characteristics; mono or stereo source characteristics. The creative engine and the validator use **declared capabilities**, never an assumption that every instrument supports the same expression. An unsupported request is refused or reported, never approximated silently. A mute that is not a sampled articulation is never presented as one, and synthetic brass is never substituted silently for a sampled trumpet.
- **Qualification status is explicit and layered**: asset loaded, rendered correctly with its articulations, resource-suitable, licence-suitable, and musically accepted are separate facts (see Validation). A candidate that does not qualify is reported as unqualified or unavailable, not hidden.
- **Provisioning is explicit, reproducible and idempotent.** It runs only in MANAGEMENT while idle, from a locally supplied and integrity-verified source or an explicit operator-run maintenance step; repeating it yields the same installed state. Normal startup, rehearsal and performance never download, update or replace instruments. Instruments are never bundled into Git, the devcontainer or ordinary software releases. An appliance can be re-provisioned for recovery without internet access during normal operation. The provisioning transport is deliberately undecided (I20).
- **Admission.** An installation is admitted against the shared storage policy (ADR 0020) with its *peak* footprint: archive, extracted copy, temporary files and concurrent reservations counted together. A request that would violate admission or the global reserve is refused before any write and leaves installed instruments unchanged. Installation is transactional: a failed or interrupted installation leaves the previous complete installation or nothing, never a partial instrument.
- **Protection.** Installed factory instruments are persistent managed assets, distinct from USB cache, creative working data, approved rendered audio and AI models. Ordinary cache eviction and creative cleanup never remove them. Removal or replacement is an explicit MANAGEMENT action that first lists every draft, recipe and retained source that could then no longer be edited or regenerated. **Approved and published audio never depends on an installed instrument** and stays playable after removal.
- **Palette target.** The curated target palette and researched candidates are in spec §8.5; the catalogue is a target, not a guarantee. Identified gaps (felt piano, harmonium, flugelhorn) stay gaps or future candidates until a qualified free source exists.
- **Advanced synthesis is first-class (extension of 2026-12-25).** A **synthesis profile registry**, independent of the engine, describes curated profiles (identity, category, role, bounded parameters and ranges, resolved engine, version and assets, licence, provenance, qualification status). Profiles resolve to engine parameters in an adapter; changing the engine keeps profile identity and reports what it cannot reproduce. Bounded evolution parameters and restraint limits are part of the profile contract. **One versatile, qualified engine is preferred to several partially integrated ones.** Surge XT (primary), Yoshimi and Cardinal (alternatives; Cardinal experimental) are candidates to evaluate (I23, I24, I25); none is selected, and any engine, including its licence (Surge XT is understood to be GPL-3), needs its own technology ADR because AGENTS.md requires an ADR for a new runtime dependency.
- **Managed synthesis assets.** Engines, presets and wavetables are a managed category with an initial additional budget of about 1 GiB, recorded provenance, licence, checksums and versions, explicit offline provisioning and the same admission, protection and removal rules as instruments. Runtime downloads and network dependencies are prohibited. A layer's reproducibility record (engine version, profile and preset, parameters, asset digests, musical context, seed) is kept with its stem; approved stems never depend on the engine.
- **Stages and terms (consolidation, spec §8.9).** *Candidate*, *qualified*, *selected*, *provisioned* and *available* are distinct. Only available items (qualified, selected where a technology choice was needed, provisioned, licence recorded) are offered as production-ready; every other candidate, gap or unqualified item is listed with its status and is never exposed or substituted silently.
- **Versioning (consolidation, spec §8.8.9).** Stable profile identity, versioned profile definition, versioned engine-specific mapping, engine version, preset version with asset digests, resolved parameters, musical context with seed, and the immutable stem are separate links. Upgrades add versions beside old ones and never change what an existing recipe resolves to; where original dependencies are unavailable, existing stems stay usable, regeneration limits are shown, regeneration with updated dependencies is an explicit new candidate and approved and published audio is unaffected. Sampled instruments carry their catalogue version in the same way. No schema or persistence form is prescribed.
- **Operation admission (consolidation, spec §10.4).** Provisioning, removal and replacement of instruments, synthesis engines, presets and wavetables are admitted only in MANAGEMENT while idle, with consequences shown first; selecting a source for a layer is a CREATIVE draft operation; read-only catalogue and storage inspection authorises no mutation. The matrix in spec §10.4 is authoritative and is enforced by the appliance for every controller.
- **No performance dependency.** PERFORMANCE never loads a sampler or reads the library; it plays approved bytes only (ADR 0024, 0025).

## Acceptance gates

The four stages of spec §8.9 stay separate, so no evidence requirement is circular. A candidate is evaluated before and independently of selection and is never provisioned for production in order to be evaluated.

- **Contract gate (no hardware):** Owner decision. Contract and fixture work (the instrument catalogue, the synthesis profile registry, versioning, admission and the layer model against a fake renderer or engine) waits for no candidate, selection or hardware result. Software evidence for the contract: I25 (bounded profile and restraint contract), and I20 (licence, provenance, footprint and reproducible provisioning of each candidate).
- **Candidate investigation (software, isolated):** I18 (SFZ and renderer suitability on Debian 13: opcode compatibility, headless rendering, articulation, multi-instrument behaviour) and I23 (synthesiser engine suitability, licences and reproducibility) in the devcontainer or scratch space. Nothing is installed on the appliance and nothing is committed.
- **Hardware qualification (temporary, operator-run):** I19 and I24 on the OptiPlex (with I07 and I14), in a scratch location outside Cue's managed storage and removed afterwards; it changes neither the installed Cue, the configuration, the recovery set nor the V1 baseline tag. Physical provisioning and clean-audition listening are A61 and A81. Musical acceptance by the band is a human decision.
- **Technology gate:** The sampler or renderer, the instrument format, the synthesiser engine and the provisioning transport each need their own technology ADR, proposed on the software evidence and accepted only with the hardware qualification evidence it names. That evidence belongs to the technology decision, not to unrelated contract work.
- **Production provisioning (after selection):** persistent installation through the documented offline provisioning and recovery mechanism, in MANAGEMENT while idle. Only provisioned, qualified items are available.

## Alternatives

- Synthesis only (rejected by the owner's quality requirement)
- Bundle libraries into releases or Git (rejected: size, licensing, reproducibility, ADR 0020 storage control)
- Download or update at start-up or on demand (rejected: offline principle, deterministic appliance)
- Make a proprietary sampler or Wine a requirement (rejected: offline, headless, licensing)
- Treat instruments as a USB-cache or creative-working-set category (rejected: eviction would silently remove editing ability)
- Accept SFZ and sfizz now (rejected: an SFZ instrument is not automatically compatible with every sampler; proprietary ARIA or Sforzando extensions exist; compatibility is the investigation)

## Consequences

Instruments become a managed footprint on the 128 GB SSD (target 5 to 8 GiB, initial configurable ceiling 10 GiB). The catalogue becomes a compatibility surface for recipes and stems. Losing an instrument limits future editing but never approved playback.

## Validation

Fixture catalogue and a fake renderer or engine (no sample libraries, no engine) prove capability-constrained recipe validation, version pinning and upgrade safety (A85), the candidate-to-available lifecycle (A84), operation admission (A83), refusal of unsupported or missing instruments without substitution, idempotent and transactional provisioning, admission refusal, protection from cleanup and independence of approved playback (A56 to A60, A67). Library audition is physical qualification (A61) and is never claimed by a test.

## Explicitly not decided

Synthesiser engine, sampler or renderer, instrument format (SFZ is preferred for investigation only), provisioning transport, catalogue serialisation, the final instrument list, quality thresholds.
