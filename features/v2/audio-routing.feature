# Cue V2 behavioural scenarios: buses A and B, device profiles, safe refusal, attenuation-only normalisation
# NOT executed by a BDD framework. Status tags (exactly one per scenario):
#   @status:implemented  behaviour exists; @test tags name the verifying unittest tests (checked by tests/test_v2_features.py)
#   @status:planned      agreed direction; no implementation, no @test tags allowed
#   @status:proposed     depends on an owner decision (@decision:NNNN names the Proposed ADR); not agreed behaviour
#   @status:experimental capability that may be dropped after qualification; never required for playback
#   @status:hardware     qualification on physical hardware (docs/V2-QUALIFICATION.md); a simulated test never satisfies it
# @spec:<ID> links to docs/specs/creative-performance-appliance.md (acceptance row Axx or requirement SP-/AI- IDs).
# Planned, proposed, experimental and hardware scenarios are NOT passing tests and must not be described as such.

Feature: Independent stereo buses, routing safety and loudness

  @status:planned @spec:A07 @spec:SP-20 @decision:0019
  Scenario: Imported and generated audio play simultaneously on independent stereo buses
    Given a composite cue with an imported stereo sample and an approved atmospheric layer
    When the operator presses GO
    Then the sample plays on Bus A and the atmosphere on Bus B

  @status:planned @spec:A11 @spec:SP-23 @decision:0019
  Scenario: Unsupported routing refuses playback safely
    Given a published cue requiring two independent stereo outputs
    And the interface offers only two outputs
    When the operator attempts to start the cue
    Then playback is refused with a stable reason and the cue stays armed
    And no mono, mixed or alternative output is selected

  @status:planned @spec:A11 @decision:0019
  Scenario: Extra interface mid-cue, ambiguity and transient discovery errors keep the existing rules
    Given a composite cue is playing on its bound device
    When another interface appears or discovery fails transiently
    Then the cue is not aborted and new GO is refused while ambiguous or indeterminate

  @status:hardware @spec:A12 @spec:SP-20 @decision:0019
  Scenario: Replacing a qualified interface profile requires verified physical channel mapping
    Given a different qualified interface
    When the operator selects its profile while idle
    Then the mapping is verified with authorised test signals before composite cues are admitted
    And no fallback or downmix occurs

  @status:proposed @spec:A13 @decision:0022
  Scenario: Attenuation-only normalisation never amplifies
    Given the policy is enabled with target -18 LUFS and ceiling -2 dBTP
    When a loud sample, a quiet sample and a silent sample are analysed
    Then the loud sample gets a negative gain, the quiet sample 0 dB and the silent sample is flagged unmeasurable
    And the original file digest is unchanged

  @status:implemented @spec:A13 @spec:ADR0003 @test:tests.test_mpv_integration.MpvIntegrationTests.test_level_is_pinned_at_unity_gain
  Scenario: Existing installations keep unity gain by default
    Given an existing configuration
    When any cue is played
    Then the player is pinned at unity gain without filters

  @status:planned @spec:A14
  Scenario: Combined bus peaks are validated before publication
    Given overlapping layers and a loop crossfade on one bus
    When the arrangement is prepared for publication
    Then the combined worst-case peak is computed and exceeding the budget blocks publication

  @status:proposed @spec:A13 @decision:0022
  Scenario: Normalisation policy changes never alter a playing or published cue
    Given a published build pinned to a policy revision
    When the policy changes
    Then the active build keeps its pinned gains until a new build is published and activated while idle
