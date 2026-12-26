# Cue V2 behavioural scenarios: advanced synthesis, the atmospheric sound palette and managed synthesis assets
# NOT executed by a BDD framework. See docs/specs/README.md for the status tags. Every scenario here is @status:proposed (the governing ADR is Proposed) or @status:hardware;
# none is implemented, hardware-qualified or passing. Owner-directed refinement of 2026-12-25 (spec section 8.8). No synthesiser engine is selected.

Feature: Advanced synthesis, curated atmospheric profiles and unified layers

  @status:proposed @spec:A74 @spec:§8.8.2 @decision:0033
  Scenario: No synthesiser engine is exposed as production-ready before qualification and selection
    Given the candidate engines Surge XT, Yoshimi and Cardinal and the qualification criteria
    When an engine has not passed qualification and been selected by its technology ADR
    Then it is not provisioned for production, not listed as available and not a dependency of any layer or recipe
    And it may still be evaluated in isolation as a candidate
    And one qualified engine is preferred to several partially integrated engines

  @status:proposed @spec:A74 @spec:§8.8.2 @decision:0033
  Scenario: A qualified engine renders headless, offline and reproducibly in isolation
    Given a qualified engine at a pinned version run as an isolated creative worker with no network
    When the same profile, parameters and seed are rendered twice
    Then the stereo output is reproducible within the documented determinism guarantee and the engine version is recorded
    And a crash or hang of the engine ends only that job and leaves the previous draft intact

  @status:proposed @spec:A75 @spec:§8.8.3 @decision:0033
  Scenario: Synthesis profiles are independent of the underlying engine
    Given a registry profile for dark evolving drones resolved by one engine adapter
    When another adapter replaces the engine
    Then the profile keeps its identity and a profile the new engine cannot reproduce is reported unavailable and not approximated

  @status:proposed @spec:A75 @spec:§8.8.3 @decision:0033
  Scenario: The registry offers the curated atmospheric categories honestly
    Given the eleven initial categories from dark evolving drones to warm and clean atmospheric textures
    When the registry is listed
    Then each category shows its qualified profiles and any category without one is shown as unavailable

  @status:proposed @spec:A76 @spec:§8.8.4 @decision:0033
  Scenario: Sound evolution is bounded in range and rate
    Given a profile with bounded filter movement, modulation speed, pitch instability, tension, density and width
    When a recipe asks for a value or rate of change outside the profile's bounds
    Then the recipe is refused or reported and nothing outside the bounds is rendered

  @status:proposed @spec:A76 @spec:§8.8.4 @decision:0033
  Scenario: Restraint limits keep a layer from competing with the band
    Given a restrained melodic lead profile with level, density, register and prominence limits
    When a recipe requests more prominence than the limits allow
    Then the request is limited or refused and silence remains a valid result

  @status:proposed @spec:A76 @spec:§8.8.4 @decision:0033 @decision:0024
  Scenario: Dissonance in a synthesis layer follows explicit intent
    Given an unstable and dissonant harmonics profile and uncertain source evidence
    When the layer is generated without an explicit controlled dissonance strategy
    Then no dissonance beyond the profile's neutral setting is introduced

  @status:proposed @spec:A77 @spec:§8.8.5 @decision:0024
  Scenario: Sampled and synthesised layers share one editable model
    Given a draft with a sampled cello layer and a synthesised drone layer
    When the operator disables, locks, repositions, auditions and selectively regenerates layers
    Then both kinds behave identically and unaffected layers keep their stem bytes

  @status:proposed @spec:A77 @spec:§8.8.5 @decision:0024
  Scenario: A synthesised layer records what is needed to reproduce and audit it
    Given a rendered synthesised layer
    When its record is inspected
    Then it lists the engine version, profile and preset identity, parameters, asset references with digests, musical context and seed

  @status:proposed @spec:A77 @spec:§8.8.5 @decision:0024
  Scenario: A different engine version never replaces an approved stem silently
    Given an approved stem rendered with one engine version and a newer engine installed
    When the layer is regenerated
    Then a new candidate is created and the approved and published stems keep their bytes

  @status:proposed @spec:A78 @spec:AI-14 @decision:0027
  Scenario: Creative intent becomes validated profiles and bounded parameters
    Given the request for glassy, slowly drifting texture under a sparse piano
    When the interpreter responds
    Then the draft names registry profiles and bounded parameters and does not expose the engine's full parameter space
    And an unsupported request is reported and not approximated

  @status:proposed @spec:A78 @spec:AI-14 @decision:0024
  Scenario: Profiles and bounded parameters can be chosen manually without AI
    Given no AI model is installed
    When the operator selects a profile and adjusts its bounded controls
    Then the recipe validates and renders

  @status:proposed @spec:A79 @spec:§8.8.8 @decision:0033 @decision:0020
  Scenario: Synthesis assets are a managed, offline-provisioned category
    Given an engine, presets and wavetables with recorded provenance, licence, checksums and versions
    When they are provisioned during maintenance with the network denied
    Then they are admitted against the synthesis asset budget and the global reserve and recorded in the catalogue
    And nothing is downloaded at start-up, in rehearsal or in PERFORMANCE

  @status:proposed @spec:A79 @spec:§8.8.8 @decision:0033 @decision:0020
  Scenario: Synthesis assets are protected and removal lists its consequences
    Given installed synthesis assets and drafts whose layers use them
    When cleanup runs, and later the operator removes an engine preset explicitly
    Then cleanup removes nothing and removal lists the layers that could no longer be regenerated first
    And approved stems stay playable

  @status:proposed @spec:A80 @spec:§8.8.7 @decision:0033
  Scenario: Performance plays approved audio without the engine or AI
    Given an activated published build and no synthesiser engine, preset, wavetable or AI model present
    When GO is pressed in PERFORMANCE
    Then the approved bytes play and nothing is synthesised

  @status:proposed @spec:A80 @spec:§8.8.7 @decision:0033
  Scenario: A generated atmosphere keeps stereo routing independent of USB setlist audio
    Given a composite cue with a USB sample on Bus A and a rendered atmosphere on Bus B
    When the cue is scheduled in the simulated engine
    Then the atmosphere and the sample keep independent routing and neither is mixed into the other bus

  @status:hardware @spec:A81 @spec:§8.8.2 @adr:0033
  Scenario: The engine's resource use and the atmospheric categories are measured and auditioned on the OptiPlex
    Given the engine under evaluation on the OptiPlex (temporarily, or provisioned once selected) and the rehearsal rig
    When each atmospheric category is rendered with the band's reference material and auditioned
    Then CPU, RAM, throughput and restraint against the band are recorded per category in ACCEPTANCE

  @status:proposed @spec:A76 @spec:§8.8.4 @decision:0033
  Scenario: Static profiles carry intrinsic evolution without programmable automation
    Given a static synthesis profile whose preset has built-in modulation and timbral movement
    When the profile is rendered with only its bounded static controls
    Then the intrinsic evolution stays within the profile's bounds
    And no programmable automation subsystem is required

  @status:proposed @spec:A85 @spec:§8.8.9 @decision:0033
  Scenario: Profile identity, definition, mapping, engine and preset versions are distinct and recorded
    Given a rendered layer from a profile
    When its record is inspected
    Then it lists the stable profile identity, the profile definition version, the engine-specific mapping version, the engine version, the preset version with asset digests, the resolved parameters, the context and seed and the stem digest

  @status:proposed @spec:A85 @spec:§8.8.9 @decision:0033
  Scenario: An upgrade never changes what an existing recipe resolves to
    Given a recipe authored against one preset, mapping and engine version and a newer version of each installed
    When the recipe is resolved without the operator moving it
    Then it still resolves to the versions it was authored with and not to a materially different sound

  @status:proposed @spec:A85 @spec:§8.8.9 @decision:0033
  Scenario: Missing original dependencies leave stems usable and limit regeneration visibly
    Given a layer whose original engine version or preset is no longer installed
    When the operator inspects or plays the layer and asks to regenerate it
    Then the existing stem remains usable and the missing dependencies and the limits on regeneration are shown

  @status:proposed @spec:A85 @spec:§8.8.9 @decision:0033 @decision:0024
  Scenario: Regeneration with updated dependencies is an explicit new candidate
    Given a layer with unavailable original dependencies and newer dependencies installed
    When the operator explicitly requests regeneration
    Then a new candidate is created that can be auditioned and compared and the original stem is not replaced

  @status:proposed @spec:A85 @spec:§8.8.9 @decision:0033
  Scenario: Approved and published audio is unaffected by upgrades and removals
    Given an approved stem and a published build rendered with an engine and preset
    When the engine, mapping or preset is upgraded, replaced or removed
    Then the approved and published stems keep their bytes and remain playable
