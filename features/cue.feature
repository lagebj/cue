# Canonical behavioural specification for Cue (M1).
# Not executed by a BDD framework. Each scenario carries @test:<module.Class.method> tags naming the
# unittest tests that verify it; tests/test_features.py checks that every tag resolves.

Feature: Setlist discovery

  @test:tests.test_setlist.DiscoveryTests.test_root_files_only_ignoring_nested_and_subdirectories
  Scenario: Only files in the source root are discovered
    Given audio files in the source root and in a subdirectory
    When the setlist is discovered
    Then only the root files are cues

  @test:tests.test_setlist.DiscoveryTests.test_ignores_hidden_metadata_unsupported_and_symlinks
  Scenario: Hidden files, metadata, unsupported types and symbolic links are ignored
    Given hidden files, ".DS_Store", a text file and a symbolic link beside one audio file
    When the setlist is discovered
    Then only the audio file is a cue

  @test:tests.test_setlist.DiscoveryTests.test_extensions_case_insensitive
  Scenario: Extensions are matched case-insensitively
    Given files "a.WAV", "b.Flac" and "c.mP3"
    When the setlist is discovered
    Then all three are cues

  @test:tests.test_app.AppTests.test_empty_app_snapshot @test:tests.test_validate.ValidationTests.test_loader_reports_actionable_problem_and_empty
  Scenario: An empty source is an explicit EMPTY state
    Given a source with no audio files
    When the setlist is loaded
    Then the state is EMPTY
    And GO starts nothing

  @test:tests.test_setlist.DiscoveryTests.test_source_unmodified_and_names_preserved @test:tests.test_validate.ValidationTests.test_validation_does_not_modify_source
  Scenario: Discovery never modifies the source
    Given a source with audio files
    When the setlist is discovered and validated
    Then the source files and names are unchanged


Feature: Setlist ordering

  @test:tests.test_setlist.DiscoveryTests.test_prefix_widths @test:tests.test_setlist.DiscoveryTests.test_mixed_padding_and_numeric_beyond_nine_and_ninety_nine
  Scenario: Numeric prefixes of any width are ordered by value
    Given files "010_Outro.wav", "0002_Transition.wav", "01_Intro.wav" and "003_Atmosphere.wav"
    When the setlist is discovered
    Then the order is 01_Intro, 0002_Transition, 003_Atmosphere, 010_Outro

  @test:tests.test_setlist.DiscoveryTests.test_alphabetical_case_insensitive_with_tiebreak
  Scenario: Unnumbered files are ordered case-insensitively with a deterministic tie-break
    Given files "Transition.wav", "atmosphere.wav", "Outro.wav" and "A.wav"/"a.wav"
    When the setlist is discovered
    Then order ignores case and ties are broken by the original filename

  @test:tests.test_setlist.DiscoveryTests.test_mixed_numbered_and_unnumbered
  Scenario: Numbered files precede unnumbered files
    Given numbered and unnumbered files
    When the setlist is discovered
    Then numbered files come first by number and unnumbered files follow alphabetically

  @test:tests.test_setlist.DiscoveryTests.test_duplicate_prefixes_ordered_and_warned_not_rejected
  Scenario: Duplicate prefixes are warned about but accepted
    Given "01_b.wav" and "1_A.wav"
    When the setlist is discovered
    Then both are cues ordered alphabetically
    And a warning names the duplicate prefix and files

  @test:tests.test_setlist.DiscoveryTests.test_gaps_do_not_affect_cue_numbering
  Scenario: Gaps in numbering do not affect cue positions
    Given "01_a.wav", "05_b.wav" and "20_c.wav"
    When the setlist is discovered
    Then they are cues 1, 2 and 3

  @test:tests.test_setlist.DiscoveryTests.test_spaces_and_unicode
  Scenario: Spaces and Unicode filenames are preserved
    Given filenames with spaces and non-ASCII letters
    When the setlist is discovered
    Then the names are unchanged and ordered

  @test:tests.test_setlist.DiscoveryTests.test_repeated_discovery_identical @test:tests.test_setlist.DiscoveryTests.test_timestamps_do_not_determine_order
  Scenario: Ordering is repeatable and independent of timestamps
    Given any source
    When it is discovered repeatedly or file times change
    Then the order is identical


Feature: Audio validation

  @test:tests.test_validate.ValidationTests.test_valid_wav_has_duration
  Scenario: A valid file is accepted with its duration
    Given a valid WAV
    When it is validated
    Then it is accepted with a duration

  @test:tests.test_validate.ValidationTests.test_garbage_with_supported_extension @test:tests.test_validate.ValidationTests.test_empty_file @test:tests.test_validate.ValidationTests.test_corrupt_payload_detected_by_decoding
  Scenario: A file with a supported extension but invalid content is reported
    Given a corrupt file named "bad.wav"
    When it is validated
    Then it is rejected with a diagnostic naming the file

  @test:tests.test_validate.ValidationTests.test_file_without_audio_stream
  Scenario: A file without an audio stream is rejected
    Given a file with video only
    When it is validated
    Then it is rejected for having no audio stream

  @test:tests.test_validate.ValidationTests.test_inaccessible_file
  Scenario: An inaccessible file is rejected
    Given an unreadable file
    When it is validated
    Then it is rejected as not accessible

  @test:tests.test_validate.ValidationTests.test_one_bad_file_invalidates_candidate @test:tests.test_terminal.CliEndToEndTests.test_invalid_audio_blocks_activation_and_go_is_ignored
  Scenario: One invalid file prevents activation of the whole setlist
    Given one valid and one corrupt file
    When the setlist is loaded
    Then no setlist becomes active
    And GO starts nothing

  @test:tests.test_validate.ValidationTests.test_filename_cannot_inject_options_or_shell
  Scenario: Filenames are never interpreted as commands or options
    Given a file named "-i; touch pwned $(x).wav"
    When it is validated
    Then no command is executed

  @test:tests.test_app.AppTests.test_loading_never_plays @test:tests.test_app.AppTests.test_reload_refused_during_playback_and_empty_never_activates
  Scenario: Loading or reloading never plays and cannot interrupt playback
    When a setlist is loaded
    Then nothing plays
    And a reload during playback is refused


Feature: Configuration

  @test:tests.test_config.ConfigTests.test_valid_minimal_defaults @test:tests.test_config.ConfigTests.test_valid_alsa @test:tests.test_config.ConfigTests.test_shipped_examples_parse
  Scenario: A valid configuration is accepted
    Given a valid YAML file
    When it is loaded
    Then settings are available with defaults

  @test:tests.test_config.ConfigTests.test_missing_file @test:tests.test_config.ConfigTests.test_invalid_yaml @test:tests.test_config.ConfigTests.test_not_a_mapping_and_empty @test:tests.test_terminal.CliEndToEndTests.test_invalid_configuration_exits_before_anything_plays
  Scenario: Unreadable or malformed configuration is rejected before playback
    Given a missing or malformed file
    When Cue starts
    Then it reports the problem and exits without playing

  @test:tests.test_config.ConfigTests.test_missing_required_properties @test:tests.test_config.ConfigTests.test_invalid_types @test:tests.test_config.ConfigTests.test_unsupported_format_and_unknown_keys_rejected @test:tests.test_config.ConfigTests.test_missing_source_directory
  Scenario: Missing, mistyped and unknown properties are rejected
    Given a configuration with a bad property
    When it is loaded
    Then an actionable diagnostic is produced

  @test:tests.test_config.ConfigTests.test_invalid_audio_output @test:tests.test_mpv_integration.MpvIntegrationTests.test_unavailable_audio_device_fails_without_fallback
  Scenario: ALSA output requires an explicit device and never falls back
    Given backend "alsa" without a device, or a missing device
    When Cue loads or plays
    Then it fails visibly without using another output


Feature: Operator commands and cue selection

  @test:tests.test_state.StateTests.test_load_arms_without_playing @test:tests.test_terminal.CliEndToEndTests.test_full_set_playthrough_from_terminal
  Scenario: Startup arms the first cue and plays nothing
    When Cue starts with a valid setlist
    Then the first cue is armed
    And no audio is started

  @test:tests.test_app.AppTests.test_go_plays_only_armed_cue_once
  Scenario: GO starts only the armed cue, once
    Given an armed cue
    When GO is issued twice
    Then one playback starts

  @test:tests.test_state.StateTests.test_bounds_and_invalid_load
  Scenario: NEXT and PREVIOUS move one position without wrapping
    Given the first cue armed
    When PREVIOUS is issued
    Then the first cue stays armed

  @test:tests.test_state.StateTests.test_ignored_in_every_transitional_state @test:tests.test_app.AppTests.test_commands_ignored_while_active
  Scenario: Navigation and GO are ignored while starting, playing or stopping
    Given playback is active
    When GO, NEXT, PREVIOUS or RESET is issued
    Then nothing changes

  @test:tests.test_state.StateTests.test_reset_from_complete_and_idle
  Scenario: RESET returns to the first cue when idle
    Given an idle setlist
    When RESET is issued
    Then the first cue is armed

  @test:tests.test_terminal.TerminalTests.test_ignored_commands_reported @test:tests.test_terminal.TerminalTests.test_unknown_command_reported @test:tests.test_terminal.TerminalTests.test_help_status_and_case_insensitivity
  Scenario: The terminal reports ignored and unknown commands
    When ignored or unknown commands are typed
    Then the terminal says so

  @test:tests.test_terminal.TerminalTests.test_commands_drive_app_without_own_rules @test:tests.test_terminal.TerminalTests.test_quit_stops_reading
  Scenario: The terminal only forwards commands to the application
    When commands are typed
    Then the application boundary executes them


Feature: Playback lifecycle

  @test:tests.test_app.AppTests.test_natural_completion_arms_next_then_complete @test:tests.test_mpv_integration.MpvIntegrationTests.test_natural_completion_emits_started_then_ended
  Scenario: Natural completion arms the next cue without playing it
    Given a cue is playing
    When it ends naturally
    Then the next cue is armed
    And is not started

  @test:tests.test_state.StateTests.test_boot_and_completion @test:tests.test_state.StateTests.test_single_cue_set_completes
  Scenario: Completing the final cue marks the setlist COMPLETE
    Given the last cue is playing
    When it ends naturally
    Then the state is COMPLETE
    And there is no wrap-around

  @test:tests.test_state.StateTests.test_stop_does_not_advance @test:tests.test_app.AppTests.test_stop_calls_player_and_rearms_after_confirmation @test:tests.test_mpv_integration.MpvIntegrationTests.test_manual_stop_is_stopped_not_ended
  Scenario: STOP re-arms the same cue once stopping is confirmed
    Given a cue is playing
    When STOP is issued
    Then the state is STOPPING
    And after confirmation the same cue is armed

  @test:tests.test_state.StateTests.test_stop_during_starting_rearms_once_confirmed @test:tests.test_mpv_integration.MpvIntegrationTests.test_stop_during_startup
  Scenario: STOP during startup cancels playback
    Given a cue is starting
    When STOP is issued
    Then playback is cancelled and the same cue re-armed

  @test:tests.test_state.StateTests.test_error_no_advance_and_no_implicit_retry @test:tests.test_app.AppTests.test_playback_failure_and_recovery_requires_operator @test:tests.test_state.StateTests.test_recovery_from_error
  Scenario: Playback failure does not advance and needs operator action
    Given a cue is playing
    When playback fails
    Then the state is ERROR with the cause
    And the same cue stays armed
    And nothing is retried automatically

  @test:tests.test_app.AppTests.test_player_start_failure_is_error_without_advance @test:tests.test_mpv_integration.MpvIntegrationTests.test_unreadable_file_fails_startup @test:tests.test_mpv_integration.MpvIntegrationTests.test_missing_mpv_binary_raises_synchronously
  Scenario: Startup failure is an error
    When playback cannot start
    Then the state is ERROR and no cue advances

  @test:tests.test_state.StateTests.test_unexpected_termination_is_not_completion @test:tests.test_mpv_integration.MpvIntegrationTests.test_unexpected_process_death_is_error
  Scenario: Unexpected process termination is not completion
    Given a cue is playing
    When the player process dies
    Then the state is ERROR

  @test:tests.test_mpv_integration.MpvIntegrationTests.test_ipc_disconnection_is_error_and_process_cleaned @test:tests.test_mpv_integration.MpvIntegrationTests.test_ipc_never_appearing_times_out
  Scenario: IPC loss or absence is an error and is cleaned up
    When the player connection is lost or never appears
    Then an error is reported and the process is terminated

  @test:tests.test_state.StateTests.test_stale_event @test:tests.test_state.StateTests.test_duplicate_events_ignored @test:tests.test_app.AppTests.test_stale_and_duplicate_events_cannot_touch_newer_session
  Scenario: Stale and duplicate events cannot alter a newer session
    Given a newer playback session
    When late or repeated events of older sessions arrive
    Then the newer session is unaffected

  @test:tests.test_mpv_integration.MpvIntegrationTests.test_repeated_play_request_is_rejected_while_active @test:tests.test_mpv_integration.MpvIntegrationTests.test_consecutive_cues_use_separate_processes
  Scenario: Only one cue can play at a time
    Given a cue is playing
    When another play is requested
    Then it is rejected

  @test:tests.test_app.AppTests.test_concurrent_commands_and_events_keep_state_consistent
  Scenario: Commands and events arriving concurrently keep state consistent
    When operator commands and playback events race
    Then the state stays consistent

  @test:tests.test_app.AppTests.test_snapshot_fields
  Scenario: The snapshot exposes presentation state
    When a snapshot is taken
    Then it has state, cue, position, total, next, duration, progress, error and source


Feature: Fixed output level

  @test:tests.test_mpv_integration.MpvIntegrationTests.test_level_is_pinned_at_unity_gain
  Scenario: Playback uses a fixed unity-gain level
    When the player is started
    Then volume is 100, unmuted, with no ReplayGain, normalisation or filters
    And the output level is managed outside Cue


Feature: Shutdown and resource cleanup

  @test:tests.test_mpv_integration.MpvIntegrationTests.test_close_during_playback_terminates_and_removes_runtime_dir @test:tests.test_app.AppTests.test_shutdown_closes_player_and_is_idempotent @test:tests.test_terminal.CliEndToEndTests.test_stdin_eof_shuts_down_during_playback @test:tests.test_terminal.CliEndToEndTests.test_sigterm_shuts_down_cleanly
  Scenario: Shutdown during playback stops it and removes IPC resources
    Given a cue is playing
    When Cue is quit, its input closes or it receives SIGTERM
    Then playback stops and resources are released

  @test:tests.test_mpv_integration.MpvIntegrationTests.test_ipc_files_removed_after_each_session @test:tests.test_mpv_integration.MpvIntegrationTests.test_runtime_dir_is_private
  Scenario: Session resources are removed after every playback
    When a session finishes
    Then its socket and log are removed

  @test:tests.test_mpv_integration.MpvIntegrationTests.test_hung_mpv_is_killed_after_stop_timeout
  Scenario: An unresponsive player is killed after the stop timeout
    Given the player ignores STOP
    When the stop timeout passes
    Then the process is killed


Feature: Offline operation

  @test:tests.test_terminal.OfflineTests.test_runtime_imports_no_network_modules
  Scenario: Runtime needs no network
    When Cue runs
    Then it loads no networking client libraries
