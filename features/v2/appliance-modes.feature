# Cue V2 behavioural scenarios: modes, offline operation, USB-only preservation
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

Feature: Appliance modes and preservation of the USB-only workflow

  @status:implemented @spec:A01 @test:tests.test_setlist.DiscoveryTests.test_prefix_widths @test:tests.test_setlist.DiscoveryTests.test_root_files_only_ignoring_nested_and_subdirectories
  Scenario: Existing USB-only playback keeps its ordering contract
    Given audio files named "010_Outro.wav", "0002_Transition.wav", "01_Intro.wav" and "003_Atmosphere.wav" in the USB root
    When the setlist is discovered
    Then the order is 01_Intro, 0002_Transition, 003_Atmosphere, 010_Outro
    And subdirectories are ignored

  @status:implemented @spec:A02 @test:tests.test_ingest.ActivationBoundaryTests.test_insertion_during_playback_waits_then_activates_automatically_when_idle
  Scenario: USB-only import activates silently when idle and waits while playing
    Given the USB-only profile and a cue is playing
    When a new valid setlist is inserted
    Then it is imported and validated but not activated until idle
    And activation never starts audio

  @status:implemented @spec:A05 @test:tests.test_state.StateTests.test_stop_does_not_advance @test:tests.test_app.AppTests.test_natural_completion_arms_next_then_complete
  Scenario: STOP re-arms the same cue and natural completion arms the next in the USB-only workflow
    Given a raw USB cue is playing
    When the operator presses STOP
    Then the same cue is armed and nothing advances
    And natural completion of a cue arms the next cue without playing it

  @status:implemented @spec:A05 @test:tests.test_state.RehearsalNavigationTests.test_navigation_moves_freely_one_step_and_never_plays_or_wraps @test:tests.test_state.RehearsalNavigationTests.test_complete_state_navigation
  Scenario: Navigation never plays, never wraps and is ignored while playing
    Given a setlist with several cues
    When NEXT, PREVIOUS or RESET are pressed
    Then they move only while idle and never start audio
    And PREVIOUS from COMPLETE arms the final cue

  @status:implemented @spec:A04 @test:tests.test_hid.HeldButtonTests.test_button_held_during_reconnect_does_not_command
  Scenario: One held or repeated press and stale events produce at most one command
    Given a held button at connect or reconnect
    When events are replayed or the press repeats
    Then no extra command is issued

  @status:implemented @requires-hardware @spec:A03 @test:tests.test_m2_config_cli.SimulatedUsbCliTests.test_import_activates_then_restarts_from_cache_without_source_and_never_plays @test:tests.test_terminal.OfflineTests.test_runtime_imports_no_network_modules
  Scenario: The appliance restores its cached set silently without a stick, network or phone
    Given a committed cache and no USB stick
    When the service restarts
    Then the cached setlist is restored and nothing plays
    And no network module is imported at runtime

  @status:hardware @spec:A03
  Scenario: Cold boot is silent and offline on the OptiPlex without monitor, keyboard or phone
    Given a deployed revision, no network, no monitor, the real pedal and a qualified interface
    When the appliance is cold booted three times
    Then it reaches READY within the recorded time or an explicit NOT READY and never plays

  @status:proposed @spec:A25 @decision:0016
  Scenario: Mode changes are explicit, idle-only and never start audio
    Given the appliance is idle in PERFORMANCE
    When the operator enters CREATIVE then returns to PERFORMANCE
    Then no audio starts, creative jobs are stopped before PERFORMANCE and a held pedal sends no command across the transition
    And a mode change while any audio is active is refused

  @status:planned @spec:A25 @adr:0025
  Scenario: A creative worker cannot enter or affect PERFORMANCE
    Given a creative job is running
    When the operator requests PERFORMANCE
    Then the job is cancelled and joined before PERFORMANCE is armed, or the transition is refused with a reason

  @status:planned @spec:A28 @adr:0025
  Scenario: Playback is unaffected when every creative and AI worker is absent or crashed
    Given a published show and no creative or AI process installed or running
    When the operator presses GO and STOP
    Then the show plays and stops normally

  @status:proposed @spec:A24 @decision:0017
  Scenario: Profile selection between USB-only and prepared show is explicit and idle-only
    Given a prepared show is selected
    When another USB stick is inserted
    Then it may be staged but the selected show, its order and its asset bytes do not change
