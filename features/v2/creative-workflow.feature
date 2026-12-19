# Cue V2 behavioural scenarios: rehearsal creation workflow, constrained AI, approval and immutable publication
# NOT executed by a BDD framework. Status tags (exactly one per scenario):
#   @status:implemented  behaviour exists; @test tags name the verifying unittest tests (checked by tests/test_v2_features.py)
#   @status:planned      agreed direction; no implementation, no @test tags allowed
#   @status:proposed     depends on an owner decision (@decision:NNNN names the Proposed ADR); not agreed behaviour
#   @status:experimental capability that may be dropped after qualification; never required for playback
#   @status:hardware     qualification on physical hardware (docs/V2-QUALIFICATION.md); a simulated test never satisfies it
# @spec:<ID> links to docs/specs/creative-performance-appliance.md (acceptance row Axx or requirement SP-/AI- IDs).
# Planned, proposed, experimental and hardware scenarios are NOT passing tests and must not be described as such.

Feature: Creative sessions, recipes, AI interpretation and publication

  @status:planned @spec:A15 @decision:0024
  Scenario: Pedal GO and STOP drive a bounded capture from the selected input only
    Given CREATIVE mode with capture armed on one selected input
    When the operator presses GO then STOP
    Then a bounded take is finalised and nothing is played back or passed through

  @status:hardware @spec:A15 @decision:0024
  Scenario: Capture from isolated rehearsal sends has no unintended pass-through
    Given isolated sends from the rehearsal rig
    When a take is captured with the pedal
    Then the recorded channel is the selected one and no dry signal is routed to the outputs

  @status:planned @spec:A15 @decision:0024
  Scenario: Capture is unavailable in PERFORMANCE and a cancelled job leaves no valid asset
    Given PERFORMANCE mode
    When capture is requested
    Then it is refused
    And a cancelled capture in CREATIVE leaves a consistent draft without an approved asset

  @status:planned @spec:A16 @decision:0024
  Scenario: One captured take supports several distinct interpretations
    Given one captured take and its analysis
    When a sparse piano, a dark texture and both are rendered
    Then each candidate is individually auditionable without a new recording
    And low-confidence notes are rejected or flagged

  @status:planned @spec:A17 @decision:0024
  Scenario: An imported sample serves as reference without being modified
    Given an imported sample
    When a complementary stem is generated from it
    Then the sample bytes are unchanged and the approved stem plays in sync on Bus B

  @status:planned @spec:A18 @spec:AI-04 @decision:0024
  Scenario: AI proposals are validated drafts or clear clarifications
    Given a prompt describing instruments, density and behaviour
    When the interpreter responds
    Then the result is a schema-valid draft with stated assumptions or a specific question
    And unsupported capabilities are reported instead of invented

  @status:planned @spec:A18 @spec:AI-09 @decision:0024
  Scenario: Malformed, oversized or hostile model output is rejected
    Given model output containing unknown fields, commands, paths or oversized text
    When it is validated
    Then it is rejected and manual recipe editing remains available

  @status:planned @spec:A18 @spec:AI-05 @decision:0024
  Scenario: The AI never activates, publishes or changes settings
    Given a draft proposed by the AI
    When validation succeeds
    Then nothing is audible, approved, published or activated until the operator acts

  @status:planned @spec:A16 @spec:§8.1 @decision:0024
  Scenario: Manual and AI-assisted recipe creation produce the same validated recipe form
    Given the same intent entered manually and through the AI
    When both are validated
    Then both resolve to recipes in the supported schema

  @status:planned @spec:A20 @decision:0020
  Scenario: Approval binds exact bytes and publication creates an immutable version
    Given an approved candidate and an arrangement
    When the operator publishes
    Then a manifest with digests and the complete dependency closure is created and the previous build is kept

  @status:planned @spec:A20 @decision:0020
  Scenario: The published show plays identically after reboot with AI and creative services disabled
    Given an activated published build
    When the appliance is rebooted with no model and no network
    Then GO plays the same bytes and nothing is generated

  @status:experimental @spec:A19 @decision:0024
  Scenario: Optional live generation is disabled when resources are short
    Given qualified live experimentation in CREATIVE
    When CPU or latency limits are exceeded
    Then the live feature is aborted and capture-first remains available
    And no published show is affected

  @status:hardware @spec:A30
  Scenario: Full band rehearsal workflow from capture to composite playback
    Given the complete rehearsal rig
    When the band creates, approves, publishes and plays a cue
    Then the composite cue plays on separate FOH buses with silence and repeat working as authored
