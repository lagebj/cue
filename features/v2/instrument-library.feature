# Cue V2 behavioural scenarios: sampled instrument library, capability catalogue and provisioning
# NOT executed by a BDD framework. See docs/specs/README.md for the status tags. Every scenario here is @status:proposed (the governing ADR is Proposed) or @status:hardware;
# none is implemented, hardware-qualified or passing. Owner-directed refinement of 2026-12-25 (spec sections 8.5 to 8.7 and 10.4).

Feature: Factory instrument library, capability catalogue and offline provisioning

  @status:proposed @spec:A56 @spec:§8.5 @decision:0033
  Scenario: Free versioned acoustic instruments are provisioned explicitly and used offline
    Given a fixture instrument library with recorded version, digest, licence and attribution
    And the appliance is idle in MANAGEMENT with no network
    When the operator provisions it, and provisions it again
    Then the instruments are installed once, the second run changes nothing, and the catalogue records the provenance
    And nothing is downloaded, updated or replaced at start-up, in rehearsal or in PERFORMANCE

  @status:proposed @spec:A57 @spec:§8.5.6 @decision:0033
  Scenario: A missing or incompatible instrument is reported without substitution
    Given a draft layer that uses an instrument that is missing, corrupt or incompatible
    When the draft is validated or rendered
    Then the layer is reported with a stable reason and no other instrument is substituted silently

  @status:proposed @spec:A57 @spec:§8.5.3 @decision:0033
  Scenario: Synthetic brass or filtered audio is never presented as a sampled trumpet or mute
    Given a catalogue where the sampled Harmon-muted trumpet is unavailable
    When a layer asks for a Harmon-muted trumpet
    Then the request is reported as unavailable and a simulated mute is not offered as the sampled articulation

  @status:proposed @spec:A58 @spec:§11.1 @decision:0033 @decision:0020
  Scenario: An instrument installation that violates storage admission is refused safely
    Given an installation whose archive, extraction, scratch and concurrent reservations exceed the instrument ceiling or the global reserve
    When the operator starts the installation
    Then it is refused before any write and the installed instruments are unchanged
    And an installation interrupted midway leaves the previous complete state

  @status:proposed @spec:A59 @spec:§8.5.7 @decision:0033
  Scenario: Performance playback is independent of installed instruments
    Given an activated published build and no instrument library, sampler or renderer present
    When GO is pressed in PERFORMANCE
    Then the approved bytes play and no instrument is loaded

  @status:proposed @spec:A59 @spec:§8.5.7 @decision:0033
  Scenario: Removing an instrument shows its consequences and never breaks approved audio
    Given drafts that use an installed instrument and an approved asset rendered from it
    When the operator removes the instrument in MANAGEMENT
    Then the affected drafts and recipes that could no longer be regenerated are listed before confirmation
    And the approved asset stays playable and byte-identical

  @status:proposed @spec:A60 @spec:§8.5.5 @decision:0033
  Scenario: Declared instrument capabilities constrain valid recipes
    Given an instrument that declares no legato articulation and a limited note range
    When a recipe asks it for legato or for notes outside its range
    Then the recipe is refused or reported and is not approximated silently

  @status:proposed @spec:A67 @spec:§11.2 @decision:0033 @decision:0020
  Scenario: Cleanup never removes factory instruments
    Given instruments installed and the creative working set and USB cache at their limits
    When automatic cleanup and cache eviction run
    Then no factory instrument is removed and only explicit MANAGEMENT removal can remove one

  @status:hardware @spec:A61 @spec:§8.5.4 @adr:0033
  Scenario: Instruments are qualified by technical validation and by audition on the appliance
    Given candidate instruments provisioned on the OptiPlex
    When clean audition WAVs of original reference phrases are rendered at comparable levels and auditioned by the band
    Then loading, rendering and articulation, resource use, licence and musical quality are recorded separately per instrument
    And unqualified instruments and identified gaps are listed honestly in ACCEPTANCE

  @status:proposed @spec:A84 @spec:§8.9 @decision:0033
  Scenario: A candidate is evaluated in isolation without becoming a dependency
    Given a candidate renderer and a candidate instrument evaluated in the devcontainer with licence-clean fixtures
    When the evaluation finishes
    Then nothing is committed, nothing is installed on the appliance and no recipe or catalogue entry depends on the candidate
    And the candidate was not selected or provisioned in order to be evaluated

  @status:proposed @spec:A84 @spec:§8.9 @decision:0033
  Scenario: Contract and fixture work does not wait for a candidate or hardware evidence
    Given no renderer is selected and no hardware evaluation has run
    When the catalogue, the capability validation and the layer model are exercised against a fake renderer
    Then they behave as specified and none is blocked by selection or by an OptiPlex result

  @status:proposed @spec:A84 @spec:§8.9 @decision:0033
  Scenario: Only qualified, selected and provisioned items are offered as available
    Given instruments that are a candidate, unqualified, a gap, qualified but not provisioned, and qualified and provisioned
    When the catalogue is listed to the operator
    Then only the last is offered as available and the others show their status and reason without substitution

  @status:hardware @spec:A84 @spec:§8.9 @adr:0033
  Scenario: Temporary evaluation on the OptiPlex leaves the V1 baseline and the installed Cue unchanged
    Given an operator-authorised temporary evaluation of a candidate in a scratch location on the OptiPlex
    When it measures resources, footprint, isolation and impact on existing playback and is then removed
    Then the installed Cue, its configuration, the recovery set and the V1 baseline tag are unchanged and no audio played without the operator
