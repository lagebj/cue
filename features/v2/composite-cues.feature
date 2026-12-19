# Cue V2 behavioural scenarios: logical cues with several layers and their termination
# NOT executed by a BDD framework. Status tags (exactly one per scenario):
#   @status:implemented  behaviour exists; @test tags name the verifying unittest tests (checked by tests/test_v2_features.py)
#   @status:planned      agreed direction; no implementation, no @test tags allowed
#   @status:proposed     depends on an owner decision (@decision:NNNN names the Proposed ADR); not agreed behaviour
#   @status:experimental capability that may be dropped after qualification; never required for playback
#   @status:hardware     qualification on physical hardware (docs/V2-QUALIFICATION.md); a simulated test never satisfies it
# @spec:<ID> links to docs/specs/creative-performance-appliance.md (acceptance row Axx or requirement SP-/AI- IDs).
# Planned, proposed, experimental and hardware scenarios are NOT passing tests and must not be described as such.

Feature: Composite cues, layers, silence and termination

  @status:planned @spec:A06 @decision:0017
  Scenario: A published show survives removal of the USB stick and cache eviction
    Given a published show that uses imported audio
    When the stick is removed and the USB cache is evicted
    Then the show still plays all required audio

  @status:planned @spec:A07 @decision:0019
  Scenario: One GO starts every layer of a composite cue on the shared clock
    Given a cue with an imported sample on Bus A and a generated texture on Bus B
    When the operator presses GO
    Then one logical cue is started and each layer starts at its offset on one timeline

  @status:hardware @spec:A07 @decision:0019
  Scenario: Physical outputs carry the right buses without bleed and with the piano offset
    Given a qualified four-output interface and a composite cue
    When GO is pressed with the audio loopback attached
    Then Bus A appears only on its jacks and Bus B only on its jacks
    And the delayed layer starts at its authored offset

  @status:planned @spec:A10 @spec:§6.4 @decision:0019
  Scenario: Layers support one-shot, loop, intro-loop-outro and fixed-offset behaviour
    Given manually prepared fixtures for each layer type
    When the cue is played in the engine under test
    Then each layer starts, loops and releases per its manifest

  @status:hardware @spec:A10 @decision:0019
  Scenario: Repeated seam playback, stop mid-intro and stop near the seam are clean
    Given loop assets on the qualified interface
    When the cue loops for 60 minutes and STOP is pressed at varied moments
    Then there are no dropouts or audible discontinuities and release stays within its bound

  @status:planned @spec:A08
  Scenario: Deliberate silence and manual triggering are valid states
    Given a cue whose layers have finished or a song with gaps between cues
    When time passes without a GO
    Then the appliance stays silent and READY, with no automatic next cue

  @status:proposed @spec:A08 @spec:§6.2 @decision:0018
  Scenario: STOP ends a sustained prepared cue normally and arms the next cue
    Given a prepared cue with an indefinite required layer and a finished sample
    When the operator presses STOP
    Then every pending start is cancelled and the loop ends with its bounded release
    And the next cue is armed without playing

  @status:proposed @spec:A08 @decision:0018
  Scenario: Early STOP of a finite prepared cue re-arms the same cue
    Given a finite prepared cue is playing
    When the operator presses STOP
    Then the same cue is armed

  @status:proposed @spec:A09 @spec:§6.1 @decision:0018
  Scenario: A second STOP during STOPPING aborts locally and no orphan sound follows
    Given a cue is releasing after STOP
    When STOP is pressed again
    Then all in-appliance audio stops at once, delayed starts never occur and the interrupted cue is armed

  @status:planned @spec:A09
  Scenario: GO is ignored while a cue is PLAYING or STOPPING
    Given a composite cue is playing or releasing
    When GO is pressed
    Then nothing starts and nothing is queued

  @status:planned @spec:A08 @spec:§6.4
  Scenario: A failed required layer aborts the whole cue visibly
    Given a composite cue
    When a required layer fails to start
    Then every layer is stopped, the error is shown, nothing advances and no automatic restart occurs

  @status:planned @spec:A12 @spec:A11 @decision:0019
  Scenario: Layer offsets and loops use one sample clock without drift
    Given a long loop and a delayed layer
    When the cue runs for the soak duration
    Then alignment of simultaneous stems does not drift beyond the qualified bound
