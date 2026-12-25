# Cue V2 behavioural scenarios: persistent review and independent audition of retained material
# NOT executed by a BDD framework. See docs/specs/README.md for the status tags. Every scenario here is @status:proposed (the governing ADR is Proposed) or @status:hardware;
# none is implemented, hardware-qualified or passing. Owner-directed refinement of 2026-12-25 (spec sections 8.10 and 8.11).

Feature: Persistent cue review and independent audition

  @status:proposed @spec:A96 @spec:§8.11.1 @decision:0024
  Scenario: A retained cue is reviewed after restarting the appliance
    Given a retained draft cue and an appliance that was restarted
    When the operator enters CREATIVE and opens the cue from the library
    Then the cue and its version identity are shown and no revision was created

  @status:proposed @spec:A96 @spec:§8.11.1 @decision:0024
  Scenario: Material is reviewed without an active creative session
    Given retained captures and candidates and no open session
    When the operator browses and auditions them
    Then review works and no session is needed

  @status:proposed @spec:A96 @spec:A97 @spec:§8.11.2 @decision:0024
  Scenario: A generated atmosphere is auditioned without any connected audio input
    Given retained rendered layers and no input source connected
    When the operator auditions the complete generated atmosphere
    Then only the generated layers are heard and neither the source capture nor live input is involved

  @status:proposed @spec:A96 @spec:§8.11.1 @decision:0033
  Scenario: Retained audio is auditioned without the original sampler, synthesiser or AI model
    Given retained rendered stems and no sampler, engine or AI model installed
    When the operator auditions them
    Then they play from the retained bytes and nothing is regenerated

  @status:proposed @spec:A96 @spec:§8.11.1 @decision:0024
  Scenario: Review does not need the original import stick or a network
    Given a composite cue whose imported audio is owned by the appliance
    When it is reviewed with the stick removed and no network
    Then it can be auditioned from retained bytes

  @status:proposed @spec:A97 @spec:§8.11.2 @decision:0024
  Scenario: Individual instrument layers are auditioned
    Given a draft with several layers
    When the operator auditions one layer
    Then only that layer is heard and the stored layer state is unchanged

  @status:proposed @spec:A97 @spec:§8.11.2 @decision:0024
  Scenario: Retained alternatives are compared
    Given two retained alternative candidates
    When the operator auditions each in turn
    Then each plays its own bytes and neither is approved or promoted by listening

  @status:proposed @spec:A97 @spec:§8.11.2 @decision:0024
  Scenario: Audition-only solo and mute leave stored state untouched
    Given a draft with enabled layers
    When the operator solos one layer and mutes another during audition
    Then the stored layer enablement, recipes, approvals and builds are unchanged

  @status:proposed @spec:A97 @spec:§8.11.3 @decision:0024
  Scenario: Selection and navigation never start audio
    Given idle review
    When the operator selects an item and moves to the previous or next item
    Then no audio starts and playback starts only on an explicit start

  @status:proposed @spec:A97 @spec:§8.11.3 @decision:0024
  Scenario: A selected cue can be restarted and repeated
    Given an auditioned cue
    When the operator restarts it and requests a repeat
    Then it plays again from the beginning and stays stoppable

  @status:proposed @spec:A98 @spec:§8.11.4 @decision:0024 @adr:0019
  Scenario: Authored loop and release behaviour is previewed in the simulated engine
    Given a cue with delayed starts, a loop, a sustained layer and an authored release
    When the authored preview runs
    Then each behaviour is reproduced, an indefinite cue stays explicitly stoppable and the performance version is not modified

  @status:proposed @spec:A98 @spec:§8.11.4 @decision:0024 @adr:0019
  Scenario: A complete composite cue is auditioned on the correct buses
    Given a composite cue of an imported sample and a generated atmosphere
    When it is auditioned
    Then the sample is on Bus A, the atmosphere on Bus B and an audition level applies that does not change the published gains

  @status:proposed @spec:A99 @spec:§8.11.6 @decision:0024
  Scenario: Published material is reviewed without changing the active performance build
    Given an activated build and a different published cue in the library
    When the operator auditions the published cue
    Then the active build, the setlist position and the armed cue are unchanged

  @status:proposed @spec:A99 @spec:§8.11.6 @decision:0024 @decision:0023
  Scenario: Audition is refused while PERFORMANCE playback is active
    Given a performance cue is playing
    When an audition is requested
    Then it is refused with a stable reason code and the playing cue is unaffected

  @status:proposed @spec:A99 @spec:§8.11.6 @adr:0016 @decision:0024
  Scenario: The previous performance selection is intact on return to PERFORMANCE
    Given an armed performance cue before entering CREATIVE and a review session
    When the operator returns to PERFORMANCE through the explicit mode transition
    Then the same cue is armed and no audio started

  @status:proposed @spec:A99 @spec:§8.11.5 @decision:0024
  Scenario: Raw source audition uses a safe route and never enables live monitoring
    Given a source capture
    When the operator auditions it
    Then it plays through an explicitly selected audition route and live input monitoring stays off

  @status:proposed @spec:A99 @spec:§8.11.3 @spec:§8.10.8 @decision:0024
  Scenario: Nothing plays on selection, generation completion or mode transition
    Given a finished generation job, a selected item and a mode transition
    When each occurs
    Then no audio starts without an explicit operator start

  @status:proposed @spec:A99 @spec:§8.11.7 @decision:0024
  Scenario: Listening never approves, publishes or promotes
    Given an audited candidate
    When the operator has listened to it repeatedly
    Then it is neither approved, published nor promoted until an explicit authoring action

  @status:proposed @spec:A99 @spec:§8.11.7 @decision:0024
  Scenario: Review leads to authoring only by explicit operations
    Given a review of an approved cue
    When the operator creates a draft from it and regenerates one layer
    Then the approved cue is unchanged and the draft follows the authoring contracts

  @status:hardware @spec:A99 @spec:A98 @spec:§8.11.5
  Scenario: Audition through the configured USB interface keeps Bus A and Bus B routing and a safe level
    Given the OptiPlex with the configured USB interface
    When a composite cue and a source capture are auditioned
    Then routing, audition level and the absence of live monitoring are recorded in ACCEPTANCE
