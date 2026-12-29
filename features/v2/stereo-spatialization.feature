# Cue V2 behavioural scenarios: placement, width, movement, spatial effects and their performance reproduction
# NOT executed by a BDD framework. Status tags (exactly one per scenario):
#   @status:implemented  behaviour exists and is backed by existing automated tests (@test tags); governed only by Accepted ADRs
#   @status:planned      agreed behaviour awaiting implementation; no @test, no unresolved @decision
#   @status:proposed     awaits an owner decision; @decision:NNNN names the unresolved (Proposed) ADR; not agreed behaviour
#   @status:experimental capability that may be dropped after qualification; never a dependency of performance playback
#   @status:hardware     physical qualification procedure (docs/V2-QUALIFICATION.md); satisfied only by a dated acceptance record, never by a test
# Independent dimensions: @requires-hardware marks a software scenario whose physical behaviour is still unqualified;
# @adr:NNNN names the governing ADR (any status for planned/hardware/experimental, Accepted for implemented).
# @spec:<ID> links to docs/specs/creative-performance-appliance.md (acceptance row Axx, requirement SP-/AI-, or section).
# Planned, proposed, experimental and hardware scenarios are NOT passing tests and must not be described as such.

Feature: Creative stereo spatialization

  @status:planned @spec:A33 @spec:SP-01 @spec:SP-06 @adr:0021
  Scenario: Generate spatially distinct atmospheric layers
    Given a creative recipe containing a piano and a synth
    And the piano is positioned slightly left
    And the synth is centered
    When the candidate is rendered
    Then the rendered stereo audio preserves the intended placement
    And the original source audio remains unchanged

  @status:planned @spec:A33 @spec:SP-02 @adr:0021
  Scenario: Panning a mono source differs from adjusting a stereo source
    Given a mono layer and a stereo layer in one recipe
    When position and width are set
    Then the mono layer is placed and the stereo layer has its width and balance adjusted independently of position

  @status:planned @spec:A33 @spec:SP-08 @adr:0021
  Scenario: Centered, narrow and static layers remain valid
    Given a recipe with no movement and a narrow centered layer
    When it is validated and rendered
    Then it is accepted without any movement or width being added

  @status:planned @spec:A33 @spec:SP-07 @adr:0021
  Scenario: Defaults avoid hard panning and intrusive movement
    Given a new layer with default spatial settings
    When it is rendered
    Then it is not hard panned and has no movement

  @status:planned @spec:A33 @spec:SP-04 @adr:0028
  Scenario: Alternating or randomised placement is deterministic and only when selected
    Given a layer with alternating placement selected and a recorded seed
    When it is rendered twice
    Then both renders place the same events identically
    And a layer without it never alternates

  @status:planned @spec:A37 @spec:SP-03 @spec:SP-31 @adr:0028
  Scenario: Slow bounded movement has no discontinuities
    Given a layer with slow drift of bounded depth and rate
    When it is rendered
    Then position and level change without steps and stay inside the configured bounds

  @status:planned @spec:A33 @spec:SP-05 @adr:0028
  Scenario: Stereo delay, reverb and ping-pong are optional qualified effects
    Given a layer with ping-pong delay and stereo reverb
    When it is rendered
    Then wet and dry balance follows the setting and both channels contain the effect as configured

  @status:planned @spec:A34 @spec:SP-11 @adr:0021 @adr:0028
  Scenario: Reproduce approved stereo movement during performance
    Given a published atmospheric asset with prepared stereo movement
    And the AI and creative engine are unavailable
    When the operator presses GO
    Then the approved stereo movement is reproduced
    And no new audio generation takes place

  @status:planned @spec:A35 @spec:SP-21 @adr:0019
  Scenario: Play imported and spatial creative audio simultaneously
    Given a composite cue with an imported stereo sample
    And an approved moving atmospheric layer
    When the operator presses GO
    Then the imported sample retains its original stereo image
    And the atmospheric layer plays through its separate stereo bus

  @status:planned @spec:A35 @spec:SP-22 @adr:0022
  Scenario: Normalisation gain preserves left and right balance
    Given a stereo sample with unequal channel levels and an attenuation gain
    When the gain is applied
    Then both channels change by the same dB

  @status:implemented @spec:A36 @spec:SP-23 @adr:0019 @test:tests.test_schedule_routing.AdmissionTests.test_28_unsupported_routing_refuses_the_whole_cue_before_any_audio @test:tests.test_schedule_lifecycle.RoutingLifecycleTests.test_28_unsupported_routing_refuses_before_any_state_change_or_sound
  Scenario: Reject unsupported stereo routing
    Given a published cue requiring independent stereo outputs
    And the required audio routing cannot be satisfied
    When the operator attempts to start the cue
    Then playback is refused safely
    And no unintended mono or alternative output is selected

  @status:planned @spec:A36 @spec:SP-23 @adr:0021
  Scenario: Mono FOH needs an explicit verified route or a prepared compatible version
    Given a stereo cue and a mono FOH configuration
    When the cue is admitted
    Then it is admitted only with an explicitly selected verified mono routing or a separately prepared compatible asset

  @status:planned @spec:A37 @spec:SP-12 @spec:SP-30 @adr:0028
  Scenario: Validate stereo loop continuity
    Given an atmospheric asset with prepared stereo movement
    And a defined loop region
    When the asset is prepared for publication
    Then both channels are validated
    And discontinuities and unacceptable peak levels are identified

  @status:planned @spec:A37 @spec:SP-13 @adr:0028
  Scenario: Release tails end on both channels within the bound
    Given a looping stereo layer with a configured release
    When STOP is pressed
    Then both channels reach silence within the bounded release

  @status:planned @spec:A37 @spec:SP-33 @adr:0028
  Scenario: Unacceptable phase cancellation is identified
    Given a layer whose mono sum loses more than the configured level
    When it is validated
    Then the layer is reported with the loss and approval needs explicit acknowledgement

  @status:planned @spec:A38 @spec:SP-32 @adr:0028
  Scenario: Mono audition does not change the stored asset or performance routing
    Given a candidate in CREATIVE
    When the operator auditions in mono
    Then the stored asset and published routing are unchanged

  @status:planned @spec:A35 @spec:SP-35 @adr:0021
  Scenario: Spatial behaviour is auditioned and approved before publication
    Given a draft with spatial settings
    When the operator tries to publish without auditioning and approving it
    Then publication is refused

  @status:planned @spec:A18 @spec:AI-11 @spec:SP-41 @adr:0027
  Scenario: Spatial intent is translated into validated parameters
    Given the request "keep the low synth centered, make the upper texture drift slowly between the sides, and add occasional distant piano notes slightly to the left"
    When it is interpreted
    Then the draft contains a centered low synth, a slowly drifting upper texture and sparse left-of-center piano within the supported bounds
    And any unsupported part is reported

  @status:planned @spec:SP-40 @adr:0023
  Scenario: The operator can inspect and edit spatial parameters without AI
    Given a recipe layer
    When the operator changes position, width, movement type, depth, rate, effect and wet/dry
    Then the changes are validated against the same bounds as AI proposals

  @status:hardware @spec:A38 @adr:0028
  Scenario: The band confirms the stereo arrangement from different positions
    Given an approved stereo cue on the rehearsal PA
    When band members listen from several positions and in mono
    Then the essential contribution remains musically supportive and unobtrusive

  @status:hardware @spec:A35 @adr:0029
  Scenario: Both buses have independent physical left and right channels
    Given a qualified four-output interface
    When per-channel test signals are authorised
    Then each of the four channels appears only on its mapped output
