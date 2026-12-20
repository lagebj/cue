# Cue V2 behavioural scenarios: buses A and B, device profiles, safe refusal, attenuation-only normalisation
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

Feature: Independent stereo buses, routing safety and loudness

  @status:planned @spec:A07 @spec:SP-20 @adr:0019
  Scenario: Imported and generated audio play simultaneously on independent stereo buses
    Given a composite cue with an imported stereo sample and an approved atmospheric layer
    When the operator presses GO
    Then the sample plays on Bus A and the atmosphere on Bus B

  @status:planned @spec:A11 @spec:SP-23 @adr:0019
  Scenario: Unsupported routing refuses playback safely
    Given a published cue requiring two independent stereo outputs
    And the interface offers only two outputs
    When the operator attempts to start the cue
    Then playback is refused with a stable reason and the cue stays armed
    And no mono, mixed or alternative output is selected

  @status:implemented @spec:A11 @test:tests.test_audio.Lifecycle.test_ambiguous_blocks_go @test:tests.test_audio.Lifecycle.test_unreadable_tree_blocks_go_without_state_change @test:tests.test_audio.Lifecycle.test_transient_inspection_failure_does_not_abort_playback @test:tests.test_audio.Lifecycle.test_second_interface_during_playback_does_not_interrupt_the_cue @test:tests.test_audio.Lifecycle.test_interface_lost_during_playback_then_recovery
  Scenario: Existing USB-only audio discovery keeps its four outcomes distinct
    Given the USB-only workflow with automatic interface selection
    When discovery is ambiguous before GO, indeterminate, a second device appears during playback, or the bound device is confirmed removed
    Then ambiguity and indeterminate reads refuse GO, neither aborts a running cue, a second device does not interrupt it, and confirmed removal ends the session as an error with nothing resumed

  @status:planned @spec:A11 @spec:SP-20 @adr:0019
  Scenario: Composite playback applies the same four discovery outcomes to its device profile
    Given a composite cue bound to a device profile
    When discovery is ambiguous before GO, indeterminate, another device appears during playback, or the bound device is confirmed removed
    Then GO is refused for the first two, a running cue is not interrupted by the second two cases except real removal, and confirmed removal ends the session as an error without resuming

  @status:hardware @spec:A12 @spec:SP-20 @adr:0029
  Scenario: Replacing a qualified interface profile requires verified physical channel mapping
    Given a different qualified interface
    When the operator selects its profile while idle
    Then the mapping is verified with authorised test signals before composite cues are admitted
    And no fallback or downmix occurs

  @status:planned @spec:A13 @adr:0022
  Scenario: Attenuation-only normalisation never amplifies
    Given the policy is enabled with a configured target loudness and true-peak ceiling
    When a loud sample, a quiet sample and a silent sample are analysed
    Then the loud sample gets a negative gain, the quiet sample 0 dB and the silent sample is flagged unmeasurable
    And the original file digest is unchanged

  @status:implemented @spec:A13 @spec:ADR0003 @adr:0003 @test:tests.test_mpv_integration.MpvIntegrationTests.test_level_is_pinned_at_unity_gain
  Scenario: Existing installations keep unity gain by default
    Given an existing configuration
    When any cue is played
    Then the player is pinned at unity gain without filters

  @status:planned @spec:A14
  Scenario: Combined bus peaks are validated before publication
    Given overlapping layers and a loop crossfade on one bus
    When the arrangement is prepared for publication
    Then the combined worst-case peak is computed and exceeding the budget blocks publication

  @status:planned @spec:A13 @adr:0022 @adr:0020
  Scenario: Normalisation policy changes never alter a playing or published cue
    Given a published build pinned to a policy revision
    When the policy changes
    Then the active build keeps its pinned gains until a new build is published and activated while idle
