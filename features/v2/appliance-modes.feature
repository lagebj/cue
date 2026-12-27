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

  @status:planned @spec:A25 @adr:0016
  Scenario: Mode changes are explicit, idle-only and never start audio
    Given the appliance is idle in PERFORMANCE
    When the operator enters CREATIVE then returns to PERFORMANCE
    Then no audio starts, creative jobs are stopped before PERFORMANCE and a held pedal sends no command across the transition
    And a mode change while any audio is active is refused

  @status:implemented @spec:A25 @adr:0016 @test:tests.test_modes.TransitionTests.test_a_transition_is_refused_while_any_audio_is_active_and_changes_nothing @test:tests.test_modes.TransitionTests.test_entering_performance_requires_creative_work_to_be_cancelled_and_joined @test:tests.test_modes.AdmissionTests.test_a_command_from_before_a_transition_is_stale_after_it_and_after_the_return @test:tests.test_modes.CueAppIntegrationTests.test_the_app_cannot_enter_an_unfinished_mode @test:tests.test_modes.ModeBoundaryTests.test_returning_to_performance_without_quiescence_is_refused_for_enum_and_string @test:tests.test_modes.ModeBoundaryTests.test_malformed_and_unsupported_targets_are_refused_without_effect @test:tests.test_modes.CueAppIntegrationTests.test_malformed_mode_requests_are_refused_without_exception_or_effect
  Scenario: Foundation: the mode mechanism is idle-only, epoch-fenced and PERFORMANCE-only in the deployed core
    Given the mode mechanism of CueApp with PERFORMANCE the only enabled mode, and simulated instances with every mode enabled
    When transitions are requested while audio is active, while creative work cannot be joined, and across a held press
    Then they are refused without change, a mode given as text is normalised and can never bypass the quiescence rule, malformed modes are refused, no transition starts audio, a command from an earlier control epoch is stale, and the deployed CueApp refuses CREATIVE and MANAGEMENT
    # Contract foundation only: no CREATIVE or MANAGEMENT mode is operational; the scenario above stays planned until one is.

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

  @status:planned @spec:A24 @adr:0017
  Scenario: Profile selection between USB-only and prepared show is explicit and idle-only
    Given a prepared show is selected
    When another USB stick is inserted
    Then it may be staged but the selected show, its order and its asset bytes do not change

  @status:implemented @spec:A24 @adr:0017 @test:tests.test_domain_profiles.ProfileTests.test_usb_only_activates_silently_when_idle_and_defers_while_playing @test:tests.test_domain_profiles.ProfileTests.test_prepared_show_only_stages_and_never_replaces_the_selected_show @test:tests.test_domain_profiles.ReadinessTests.test_a_missing_asset_is_not_ready @test:tests.test_domain_profiles.ReadinessTests.test_a_different_valid_show_is_never_substituted @test:tests.test_domain_remediation.ReadinessClosureTests.test_a_cue_asset_missing_from_the_builds_asset_collection_is_not_ready @test:tests.test_domain_remediation.ReadinessClosureTests.test_song_entries_without_any_cue_are_not_playable @test:tests.test_domain_remediation.ReadinessClosureTests.test_no_fallback_to_another_valid_build
  Scenario: Foundation: the logical profile contract distinguishes USB-only from prepared show on fixtures
    Given the profile contract functions and fixture builds
    When an import arrives in each profile, with and without playback, and a selected build is incomplete
    Then USB-only activates silently when idle or defers while playing, prepared show only stages and applies only by explicit idle action, and a selected build is READY only when its layers' complete asset closure is present, valid and playable, and otherwise NOT READY with no substitution
    # Logical contract only: no profile selector, persistent selection or prepared-show activation exists in the appliance.

  # ---- V4.2 ----

  @status:implemented @spec:A20 @spec:A24 @adr:0016 @adr:0020 @test:tests.test_store_publication.SelectionTests.test_activation_is_explicit_idle_only_and_silent @test:tests.test_store_publication.SelectionTests.test_an_activation_that_stops_being_idle_before_the_commit_point_is_refused @test:tests.test_store_publication.SelectionTests.test_a_recovered_selection_never_starts_playback @test:tests.test_store_publication.SelectionTests.test_activating_the_same_build_twice_is_a_visible_no_op
  Scenario: Persistent selection is explicit, idle-only and silent, and a recovered selection never starts playback
    Given a published build and a durable selection record
    When activation is requested while a cue plays, then while idle, and the appliance restarts
    Then it is refused while playing, commits active and previous atomically while idle without starting audio, and a restart restores the selection without starting any playback
    # No runtime module opens the store: the deployed appliance is the unchanged USB-only product

  # ---- REHEARSAL mode (owner direction 2026-12-27; ADR 0039, Accepted). All planned, none implemented ------------

  @status:planned @spec:A107 @adr:0039 @adr:0016
  Scenario: REHEARSAL is entered and left only explicitly while idle and never starts anything
    Given the appliance is idle in PERFORMANCE
    When the operator enters REHEARSAL and then returns to PERFORMANCE
    Then the control epoch advances at each change, pending mode-specific commands are cleared and fresh button edges are required
    And no playback, recording, generation or estimation-driven audio starts, and a change while any audio is active is refused

  @status:planned @spec:A107 @adr:0039
  Scenario: A cold boot is silent and always PERFORMANCE and display loss never changes the mode
    Given the appliance was in REHEARSAL when power was lost or the display was disconnected
    When it boots or the display link drops
    Then it starts in PERFORMANCE, silent, and the display loss starts nothing and changes no mode

  @status:planned @spec:A107 @adr:0039
  Scenario: REHEARSAL plays approved material on the same engine and needs no pedal combination
    Given an approved arrangement selected for rehearsal
    When the operator uses GO, STOP, PREVIOUS, NEXT and RESET
    Then they behave exactly as in PERFORMANCE and no chord, long press or tap gesture is required

  @status:planned @spec:A107 @adr:0039 @adr:0025
  Scenario: REHEARSAL is not a creative-generation mode
    Given the appliance is in REHEARSAL
    When capture, generation, AI interpretation, layer or gain editing, publication, settings or export is requested
    Then each is refused with a stable reason and nothing is changed

  @status:planned @spec:A107 @adr:0039
  Scenario: The mode and operation admission matrix is complete and has one authority
    Given the operation admission matrix of the specification and the mode summary by operation class
    When every operation is requested in every mode
    Then exactly the listed operations are admitted, the rest are refused with a stable reason, and the summary never contradicts the matrix

  @status:planned @requires-hardware @spec:A107 @adr:0039
  Scenario: Existing USB-only playback is unchanged by every timing and rehearsal capability
    Given the USB-only profile with raw root files, no rhythmic reference input and the new modes present but unused
    When a setlist is imported and played
    Then ordering, one-GO-one-cue, STOP re-arm, natural completion arming the next cue, idle activation and offline operation are exactly as before

  # ---- PR 29 remediation: temporary rehearsal selection (owner decision O3; ADR 0039, Accepted) --------------

  @status:planned @spec:A126 @adr:0039
  Scenario: An approved but unpublished arrangement can be selected temporarily for rehearsal
    Given an approved arrangement revision that is not published and an active performance revision
    When the operator explicitly selects it for rehearsal in REHEARSAL while idle
    Then its asset integrity and compatibility are validated, it is shown as a temporary rehearsal selection with its revision identity, and the active and previous performance revisions are unchanged

  @status:planned @spec:A126 @adr:0039
  Scenario: An unapproved draft is never rehearsal material
    Given an unapproved draft arrangement
    When it is selected for rehearsal
    Then the selection is refused with a plain reason and nothing changes

  @status:planned @spec:A126 @adr:0039 @adr:0036
  Scenario: A temporary selection is protected from housekeeping and never survives a restart
    Given a temporary rehearsal selection and a housekeeping pass
    When housekeeping runs and later the appliance restarts
    Then the selected revision and its assets were retained while selected, and after the restart no selection exists and the previous performance configuration is selected

  @status:planned @spec:A126 @adr:0039
  Scenario: Releasing a temporary selection returns safely to the active performance configuration
    Given a temporary rehearsal selection
    When it is released, another revision is selected or the mode is left
    Then the previously selected performance configuration is exactly as before, nothing starts, and the selection is never active in PERFORMANCE

  @status:planned @spec:A126 @adr:0039 @adr:0016
  Scenario: Commands issued before a mode transition are stale after it
    Given a selection or run command issued in REHEARSAL
    When the mode changes before the command is admitted
    Then it is refused as stale, a selection whose revision became unavailable is released with a reason, and nothing starts
