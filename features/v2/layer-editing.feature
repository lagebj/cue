# Cue V2 behavioural scenarios: non-destructive instrument layer editing and selective regeneration
# NOT executed by a BDD framework. See docs/specs/README.md for the status tags. Every scenario here is @status:proposed (the governing ADR is Proposed) or @status:hardware;
# none is implemented, hardware-qualified or passing. Owner-directed refinement of 2026-12-25 (spec sections 8.5 to 8.7 and 10.4).

Feature: Non-destructive layer editing, locking and selective regeneration

  @status:proposed @spec:A62 @spec:§8.6.2 @decision:0024
  Scenario: Disabling a layer excludes it from the audition and retains its stem
    Given a draft with synth, cello and trumpet layers
    When the operator disables the trumpet layer
    Then the draft audition excludes the trumpet and its recipe and stem are retained

  @status:proposed @spec:A62 @spec:§8.6.2 @decision:0024
  Scenario: Re-enabling a layer restores the same audio bytes
    Given a disabled trumpet layer
    When the operator re-enables it
    Then the layer plays the original stem and its digest is unchanged

  @status:proposed @spec:A62 @spec:§8.6.2 @decision:0024
  Scenario: Removing a layer reference is separate from deleting its asset
    Given a draft layer whose stem is also referenced by a retained candidate
    When the operator removes the layer from the draft
    Then the stem remains available to the candidate and a separate protected deletion is required to delete it

  @status:proposed @spec:A63 @spec:§8.6.3 @decision:0024
  Scenario: Adding a piano preserves the existing synth and cello performances
    Given a candidate with synth, cello and trumpet layers
    When the trumpet is disabled and a piano layer is generated
    Then the synth and cello stems are byte-identical to before
    And only the piano performance was generated

  @status:proposed @spec:A63 @spec:§8.6.3 @decision:0024
  Scenario: Selectively regenerating one layer leaves unrelated stems unchanged
    Given a candidate with several layers
    When only the trumpet layer is regenerated
    Then every other layer's stem keeps its original bytes and layer identity

  @status:proposed @spec:A63 @spec:§8.6.3 @decision:0024
  Scenario: Changes are classified by what they invalidate
    Given an arrangement with shared effects
    When a gain change, a reprocessing change, a new instrument and a change to shared processing are each applied
    Then each is handled as mix rebuild, stem reprocessing, new performance or dependent invalidation respectively
    And no unrelated musical performance is regenerated

  @status:proposed @spec:A64 @spec:§8.6.4 @decision:0024 @decision:0027
  Scenario: Locked layers survive manual and AI-assisted regeneration
    Given a locked cello layer
    When the operator or the AI requests regeneration of the arrangement
    Then the cello performance is unchanged until the operator unlocks or explicitly replaces it

  @status:proposed @spec:A65 @spec:§8.6.2 @decision:0024
  Scenario: Comparing candidate arrangements reuses existing stems
    Given two retained candidates sharing a synth stem
    When the operator compares and restores either candidate
    Then the shared stem is reused by bytes and nothing is regenerated

  @status:proposed @spec:A65 @spec:§8.6.3 @decision:0024
  Scenario: A cancelled or failed render leaves the previous draft intact
    Given a usable draft and a layer regeneration in progress
    When the render is cancelled or fails
    Then the previous draft remains usable and no partial stem is referenced

  @status:proposed @spec:A66 @spec:§8.6.2 @decision:0024 @adr:0017
  Scenario: Editing a published cue creates a draft and leaves the published revision untouched
    Given a published cue
    When the operator edits one of its layers in CREATIVE
    Then a new draft is created and the published revision and its build are unchanged

  @status:proposed @spec:A66 @spec:§8.6.6 @decision:0024 @adr:0023
  Scenario: Layer editing commands are refused in PERFORMANCE
    Given PERFORMANCE mode
    When a layer, instrument or regeneration command arrives from any controller
    Then it is refused with a stable reason code and no pedal combination provides it

  @status:proposed @spec:A67 @spec:§8.6.5 @adr:0020 @decision:0024
  Scenario: Storage cleanup preserves protected and shared stems
    Given disposable candidates sharing stems with a pinned draft and a published build
    When automatic cleanup runs under space pressure
    Then only unreferenced disposable candidates are removed and shared and protected stems are kept

  @status:planned @spec:A68 @spec:§8.6.5 @adr:0031
  Scenario: Full project restoration continues editing where dependencies exist
    Given a full project backup with layers, recipes and retained stems
    When it is restored into a clean instance with some instruments missing
    Then layers whose instrument is installed can be edited and regenerated
    And layers whose instrument is missing are reported as unable to regenerate while their stems stay usable

  @status:planned @spec:A68 @spec:§8.6.5 @adr:0031
  Scenario: A performance backup restores a playable show without the creative engine
    Given a performance backup of a published performance
    When it is restored with no creative engine, instrument library or AI model
    Then the performance plays the approved bytes and no audio is regenerated

  @status:proposed @spec:A73 @spec:AI-12 @decision:0027
  Scenario: Constrained AI change requests become validated draft commands
    Given a candidate with synth, cello and trumpet layers of which the cello is locked
    When the AI is asked to keep everything except the trumpet and to add sparse piano in the gaps
    Then it proposes validated draft commands that leave the locked and unnamed layers unchanged
    And nothing is approved, published, deleted or activated

  @status:hardware @spec:A72 @spec:§10.4
  Scenario: The management device exposes instrument arrangement and musical context
    Given the ASUS ZenPad P01Z (API 21, x86) connected to the appliance in CREATIVE
    When the operator lists instruments, toggles and locks layers, requests regeneration and inspects storage consequences
    Then musical concepts are shown without sampler, MIDI, manifest or filesystem details and the commands are admitted only in CREATIVE

  # ---- Per-layer timing behaviour and gain (ADR 0041, Proposed). Planned, none implemented ---------------------

  @status:planned @spec:A111 @adr:0041
  Scenario: Cue recommends a timing behaviour per layer from its musical role and the operator can override it
    Given a draft with a piano layer playing isolated atmosphere and a piano layer playing a rhythmic motif
    When the arrangement is inspected and the operator overrides the second layer's recommendation
    Then the first is recommended FREE_RUNNING and the second a rhythmic class, the override is stored with the operator as its source and explicit intent outranks inference

  @status:planned @spec:A111 @adr:0041
  Scenario: A timing behaviour class is not a property of an instrument type
    Given the same instrument used by two layers with different roles
    When their timing behaviour is set
    Then each layer keeps its own class and the class is never derived from the instrument alone

  @status:planned @spec:A111 @spec:A112 @adr:0041
  Scenario: A timing-sensitive layer cannot be approved without an approved degradation strategy
    Given a draft arrangement with a beat-synchronised layer and no strategy
    When the operator requests approval
    Then approval is refused naming the missing strategy and nothing is approved

  @status:planned @spec:A115 @adr:0041
  Scenario: The operator adjusts the gain of each enabled layer independently in bounded dB steps
    Given a draft with trumpet, piano and strings layers
    When the trumpet gain is reduced and the piano gain raised within bounds
    Then each change affects only its layer, stays within the bound and is shown in dB

  @status:planned @spec:A115 @adr:0041
  Scenario: Gain and timing behaviour changes alone reuse every unchanged stem
    Given a draft whose stems are rendered
    When only layer gains and timing behaviour change
    Then no stem is regenerated, every stem digest is unchanged and only a mix rebuild is required

  @status:planned @spec:A115 @spec:A111 @adr:0041
  Scenario: Gain and timing behaviour are not editable in PERFORMANCE or REHEARSAL or on a published arrangement
    Given an active published arrangement
    When a gain, timing behaviour or fallback change is requested in PERFORMANCE or REHEARSAL
    Then it is refused, and editing a published arrangement only ever creates a draft

  # ---- PR 29 remediation: attenuation-only layer gain (owner decision O6; ADR 0041, Proposed) -----------------

  @status:planned @spec:A115 @adr:0041
  Scenario: A previously attenuated layer can be raised back toward unity but not beyond
    Given a layer whose authored gain was reduced
    When the operator raises it toward its original rendered level
    Then the gain is accepted up to unity and no hidden makeup gain is applied anywhere

  @status:planned @spec:A115 @adr:0041
  Scenario: A layer gain above its original rendered level is rejected
    Given a layer at unity gain
    When a gain above unity is requested
    Then the request is refused as out of bounds, the stored gain is unchanged and layer, cue, normalisation, bus and interface or FOH gain stay distinct

  @status:planned @spec:A115 @adr:0041
  Scenario: A layer can be muted or disabled through the arrangement workflow without amplifying the others
    Given an arrangement with several enabled layers
    When one layer is muted or disabled
    Then the other layers keep their authored gains and none is raised to compensate
