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

  @status:proposed @spec:A99 @spec:§8.11.6 @decision:0024 @adr:0023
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

  # ---- Owner decision OD-02 (2026-12-25): authored preview integration checkpoint IC1

  @status:proposed @spec:A101 @spec:§8.11.9 @decision:0024 @adr:0019
  Scenario: Direct listening and the layer mix do not require the completed V5 scheduler
    Given retained rendered layers of a draft and no composite scheduler available
    When the operator auditions a layer and the basic layer mix
    Then they play from the retained bytes with temporary audition controls

  @status:proposed @spec:A101 @spec:§8.11.9 @decision:0024 @adr:0019
  Scenario: Authored creative preview uses the performance scheduling semantics
    Given the V5 scheduling contract and a V7 draft arrangement with authored offsets, a loop, a sustained layer, a release and a stop behaviour
    When the operator previews the draft at integration checkpoint IC1
    Then offsets, finite and indefinite playback, loops, releases, stop behaviour and placement follow the same scheduling semantics as PERFORMANCE and no separate scheduler runs

  @status:proposed @spec:A101 @spec:§8.11.9 @decision:0024 @adr:0019
  Scenario: Preview needs no publication and changes nothing performable
    Given an unpublished draft arrangement, a selected performance build, an armed cue and a setlist position
    When the draft is previewed
    Then the build, the armed cue, the setlist position and the published assets are unchanged

  @status:proposed @spec:A101 @spec:§8.11.9 @decision:0024 @adr:0019
  Scenario: The integration checkpoint precedes integrated qualification
    Given the roadmap
    When the checkpoint IC1 is examined
    Then it requires specific V5 and V7 contracts, adds no edge between V5 and V7 and completes before V12

  # ---- Owner decision OD-04 (2026-12-25): explicit stereo audition (F07)

  @status:proposed @spec:A103 @spec:§8.11.8 @decision:0024
  Scenario: A generated atmosphere is auditioned through a stereo-only USB interface
    Given a qualified stereo-only USB audio interface selected as an explicit stereo audition route
    When the operator auditions a complete generated atmosphere
    Then it plays through the selected stereo pair and no four-output interface is required

  @status:proposed @spec:A103 @spec:§8.11.8 @decision:0024
  Scenario: An individual rendered layer is auditioned through an explicitly selected stereo route
    Given an explicit stereo audition route
    When the operator auditions one rendered layer
    Then only that layer plays through the selected pair and the stored arrangement is unchanged

  @status:proposed @spec:A103 @spec:§8.11.8 @decision:0024
  Scenario: A temporary stereo composite preview combines Bus A and Bus B material for listening
    Given a composite cue and an explicit stereo audition route
    When the operator requests a stereo composite preview
    Then the mix is labelled an audition representation, does not claim to validate Bus A and Bus B separation and changes no stored routing

  @status:proposed @spec:A103 @spec:§8.11.8 @decision:0024 @adr:0019
  Scenario: Authored multichannel preview preserves separate buses
    Given a qualified multichannel interface and an authored multichannel audition route
    When the operator previews the composite cue
    Then Bus A and Bus B stay on their authored independent outputs

  @status:proposed @spec:A103 @spec:§8.11.8 @adr:0023 @decision:0024
  Scenario: An unqualified or invalid audition route is refused before audio starts
    Given an unqualified interface or an invalid output pair
    When the operator selects it as the audition route and requests audition
    Then it is refused with a stable reason code, no audio starts and no other device is substituted

  @status:proposed @spec:A103 @spec:§8.11.8 @decision:0024
  Scenario: Selecting an audition route starts no audio and enables no live monitoring
    Given an idle review
    When the operator selects a new audition route
    Then no audio starts and live input monitoring stays off

  @status:proposed @spec:A103 @spec:§8.11.8 @decision:0024
  Scenario: Stereo composite preview respects level and peak bounds
    Given Bus A and Bus B material whose sum would exceed the peak limit
    When a stereo composite preview is requested
    Then attenuation only is applied within the audition level bounds, no clipping reaches the interface and no published gain changes

  @status:proposed @spec:A103 @spec:§8.11.8 @decision:0024
  Scenario: Published routing is unchanged after an audition
    Given a published cue with independent Bus A and Bus B routing
    When it is auditioned on an explicit stereo route and the audition ends
    Then the published routing and the active performance profile are byte-for-byte unchanged and no audition override was persisted

  @status:proposed @spec:A103 @spec:§8.11.8 @decision:0024 @adr:0016
  Scenario: Returning to PERFORMANCE restores the previous routing and selection
    Given a performance selection and routing before a stereo audition
    When the operator returns to PERFORMANCE through the explicit mode transition
    Then the performance selection and routing are validated independently of the audition settings and no audio started

  @status:proposed @spec:A103 @spec:§8.11.8 @decision:0024
  Scenario: Loss of the audition interface fails safe
    Given an audition in progress on a stereo route
    When the interface is disconnected or becomes invalid
    Then audio stops, resources are released, no other device is substituted and nothing is approved or changed

  @status:proposed @spec:A103 @spec:§8.11.8 @adr:0019 @decision:0024
  Scenario: A multichannel performance build is rejected on insufficient physical outputs
    Given a prepared show requiring independent Bus A and Bus B outputs and a stereo-only interface
    When activation or GO is attempted
    Then the build is rejected, the buses are never silently downmixed and no audio plays

  @status:planned @spec:A103 @adr:0001
  Scenario: Existing USB-only stereo playback is unchanged
    Given an imported USB-only cue and a two-output interface
    When GO is pressed
    Then the cue plays on the existing stereo path with no audition route involved

  @status:hardware @spec:A103 @spec:§8.11.8
  Scenario: Stereo audition on an Audient iD4 or another stereo-only interface on the OptiPlex
    Given the OptiPlex with a stereo-only USB audio interface
    When a layer, an atmosphere and a stereo composite preview are auditioned and the cable is pulled
    Then route validation, levels, fail-safe behaviour and the unchanged performance selection are recorded in ACCEPTANCE

  @status:planned @spec:A96 @spec:§11.5.1 @adr:0020
  Scenario: Retained reviewable material has no age-based expiry
    Given retained cues, candidates and approved layers reviewed over many weeks
    When storage pressure rises
    Then none of them is removed automatically and removing one is an explicit, reviewed, revision-checked operator action
    # V4.2: the durable store has no age-based or recency heuristic (tests.test_store_retention.RetentionTests
    # .test_retained_content_is_never_removed_by_age_inactivity_or_absence_from_a_setlist). Review itself arrives with V7.

  # ---- Audition-only gain, mute and solo versus stored gain (ADR 0041, Proposed). Planned ----------------------

  @status:planned @spec:A115 @adr:0041
  Scenario: Audition-only gain, mute and solo are never stored
    Given a layer auditioned with a temporary gain change, a mute and a solo
    When the audition ends
    Then the arrangement's stored layer gains and revision are unchanged and the temporary settings are discarded

  @status:planned @spec:A115 @adr:0041 @adr:0022
  Scenario: Authored layer balance is distinguished from audition monitoring level and from normalisation
    Given a layer with an authored gain, a pinned normalisation gain and a temporary audition level
    When the layer is shown
    Then the three are presented as different values and only the first two are part of the approved arrangement
