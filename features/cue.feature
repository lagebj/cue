# Canonical behavioural specification for Cue (M1 playback, M2 USB import and cache, M3 USB HID controller,
# M4 appliance, M5 operational status).
# Not executed by a BDD framework. Each scenario carries @test:<module.Class.method> tags naming the
# unittest tests that verify it; tests/test_features.py checks that every tag resolves.
# V2 scenarios (planned, proposed, hardware) live in features/v2/ and are status-tagged; see docs/specs/README.md.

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


# ---------------------------------------------------------------------------------------------
# M2: USB setlist management and bounded local cache. Device behaviour below is verified with
# SIMULATED sources (lsblk fixtures, fake mount runners, temporary directories). Real udev/udisks,
# FAT/exFAT mounts, hotplug and power-loss behaviour are verified only by docs/ACCEPTANCE.md on the Dell.
# ---------------------------------------------------------------------------------------------

Feature: USB source discovery

  @test:tests.test_usb.EligibilityTests.test_usb_stick_is_eligible_with_stable_identity_not_device_name
  Scenario: An eligible USB filesystem is identified by stable information, not its device name
    Given a USB disk with a FAT32 partition
    When devices are listed under different device names
    Then the source identity is the filesystem UUID both times

  @test:tests.test_ingest.AutomaticImportTests.test_device_present_at_startup_is_imported_and_activated_without_playback
  Scenario: A device already connected at startup is imported and never starts audio
    Given a USB setlist is connected when Cue starts
    When discovery runs
    Then the setlist is imported, activated and armed at cue 1
    And no audio starts

  @test:tests.test_ingest.AutomaticImportTests.test_duplicate_notifications_do_not_repeat_the_import
  Scenario: Repeated device notifications trigger one import
    Given a connected source
    When it is reported by several consecutive scans
    Then it is imported once

  @test:tests.test_usb.EligibilityTests.test_system_disk_and_other_transports_excluded @test:tests.test_usb.EligibilityTests.test_disk_holding_the_cache_is_excluded
  Scenario: System disks and the cache disk are never sources
    Given a SATA disk, a USB disk carrying "/", and a USB disk carrying the cache
    When devices are listed
    Then none is eligible

  @test:tests.test_usb.EligibilityTests.test_non_storage_usb_peripherals_never_appear_as_block_devices
  Scenario: Non-storage devices are ignored
    Given HID controllers, audio interfaces and optical or loop devices
    When devices are listed
    Then none is eligible

  @test:tests.test_usb.EligibilityTests.test_unsupported_and_missing_filesystems_reported @test:tests.test_usb.EligibilityTests.test_ntfs_only_when_configured
  Scenario: Unsupported filesystems are reported and skipped
    Given a USB partition with ext4, no filesystem, or NTFS when only FAT32 and exFAT are configured
    When devices are listed
    Then it is not a source and the reason is reported

  @test:tests.test_ingest.AutomaticImportTests.test_multiple_sources_are_ambiguous_nothing_imported_then_recovers @test:tests.test_usb.EligibilityTests.test_multiple_partitions_and_devices_listed_deterministically
  Scenario: Several eligible sources import nothing
    Given two eligible filesystems are present
    When discovery runs
    Then nothing is imported, the status is "ambiguous" and the active setlist is unchanged
    And when only one remains it is imported

  @test:tests.test_usb.MountTests.test_mounts_read_only_with_safe_options_without_shell_and_unmounts_own_mount
  Scenario: Sources are mounted read-only with safe options and unmounted afterwards
    Given an unmounted USB filesystem
    When it is opened as a source
    Then it is mounted ro,nosuid,nodev,noexec with arguments passed without a shell
    And Cue unmounts the mount it created

  @test:tests.test_usb.MountTests.test_rw_mount_is_rejected_and_cleaned_up @test:tests.test_usb.MountTests.test_foreign_read_write_mount_is_refused_and_left_mounted
  Scenario: A writable source mount is refused
    Given a source that is mounted read-write
    When it is opened
    Then it is refused, and only a mount Cue created is unmounted

  @test:tests.test_usb.MountTests.test_foreign_read_only_mount_is_used_but_never_unmounted
  Scenario: Another application's read-only mount is used but never unmounted
    Given a filesystem already mounted read-only by another application
    When it is imported
    Then Cue reads it in place and does not unmount it

  @test:tests.test_ingest.AutomaticImportTests.test_source_access_failure_is_reported @test:tests.test_usb.MountTests.test_mount_failure_reported_without_unmount
  Scenario: Source access failure is reported
    Given a source that cannot be mounted
    When import is attempted
    Then the import fails with the reason and the active setlist is unchanged


Feature: Transactional import

  @test:tests.test_importer.ImportTests.test_successful_import_activates_committed_local_generation
  Scenario: A validated import becomes active only on activation and plays from local storage
    Given a valid source
    When it is imported
    Then nothing is active until activation
    And after activation every cue path is in the local cache

  @test:tests.test_importer.ImportTests.test_root_only_ordering_and_source_untouched
  Scenario: Import reuses root-only discovery and ordering and never modifies the source
    Given root files with mixed numeric padding, a subdirectory, a symbolic link, hidden and unsupported files
    When the source is imported
    Then the cues are the M1 order of the root audio files and the source is byte-identical

  @test:tests.test_importer.ImportTests.test_unusual_and_non_utf8_filenames_survive
  Scenario: Unusual filenames are preserved
    Given names with accents, spaces, quotes, newlines and invalid UTF-8
    When the source is imported and the cache is restarted
    Then the names are unchanged

  @test:tests.test_importer.ImportTests.test_empty_source_changes_nothing
  Scenario: An empty source changes nothing
    Given an active setlist and a source with no audio files
    When it is imported
    Then the outcome is "empty" and the active setlist is unchanged

  @test:tests.test_importer.ImportTests.test_invalid_audio_is_rejected_and_active_preserved @test:tests.test_ingest.AutomaticImportTests.test_failed_import_does_not_advance_or_reset_cue @test:tests.test_importer.RealValidationTests.test_real_audio_import_and_corrupt_audio_rejection
  Scenario: Invalid audio rejects the whole candidate and preserves the active setlist
    Given an active setlist and a candidate with one invalid file
    When the candidate is imported
    Then it fails with per-file diagnostics, validation ran on the staged copy
    And the active setlist, previous generation and current cue are unchanged

  @test:tests.test_importer.ImportTests.test_source_modified_during_import_is_detected @test:tests.test_importer.ImportTests.test_same_size_modification_during_import_is_detected
  Scenario: A source file changing during import is detected
    Given a source file modified after fingerprinting
    When it is copied
    Then the import fails and staging is removed

  @test:tests.test_importer.ImportTests.test_integrity_verification_detects_damaged_staged_copy
  Scenario: A damaged staged copy is not reported as success
    Given a staged file altered after copying
    When integrity is verified
    Then the import fails

  @test:tests.test_importer.ImportTests.test_removal_during_import_cancels_and_cleans_staging @test:tests.test_ingest.AutomaticImportTests.test_removal_during_import_cancels_and_preserves_active @test:tests.test_importer.ImportTests.test_source_io_error_mid_copy_fails_safely
  Scenario: Removal during import cancels it and preserves the active setlist
    Given an import in progress
    When the source is removed or fails with an I/O error
    Then the import is cancelled or fails, staging is removed and the active setlist is unchanged

  @test:tests.test_importer.ImportTests.test_concurrent_import_attempts_are_serialised
  Scenario: Concurrent imports are serialised
    Given an import in progress
    When another import is attempted
    Then it is refused

  @test:tests.test_ingest.AutomaticImportTests.test_failed_import_is_not_retried_until_reinsertion_or_reload
  Scenario: A failed import is not silently retried
    Given a source whose import failed
    When it stays connected
    Then no retry happens until reinsertion or RELOAD


Feature: Setlist identity

  @test:tests.test_importer.IdentityTests.test_identical_content_on_another_source_is_not_duplicated @test:tests.test_importer.IdentityTests.test_timestamps_and_labels_do_not_change_identity
  Scenario: Identical content is never copied twice
    Given the active setlist and the same files on another device with different timestamps
    When it is imported
    Then it is reported unchanged and no generation is added

  @test:tests.test_importer.IdentityTests.test_modified_renamed_added_removed_are_new_identities
  Scenario: Modified, renamed, added or removed files are new content
    Given a setlist with one file modified, renamed, added or removed
    When it is fingerprinted
    Then each variant has its own identity

  @test:tests.test_ingest.AutomaticImportTests.test_identical_reinsertion_does_not_reset_the_current_cue @test:tests.test_importer.IdentityTests.test_repeated_insertion_of_active_content_is_a_no_op
  Scenario: Reinserting an unchanged setlist keeps the current cue
    Given the active setlist with cue 2 armed
    When the same content is inserted again
    Then cue 2 stays armed and the committed state is not rewritten

  @test:tests.test_importer.IdentityTests.test_candidate_equal_to_previous_reuses_it_without_copying
  Scenario: A candidate equal to the previous generation reuses it
    Given a previous generation
    When the same content is inserted
    Then it is promoted without copying

  @test:tests.test_ingest.AutomaticImportTests.test_new_content_resets_to_first_cue_and_keeps_previous
  Scenario: New content arms cue 1 and the old setlist becomes previous
    Given an active setlist
    When different valid content is activated
    Then cue 1 is armed and the old setlist is the previous generation


Feature: Storage budget

  @test:tests.test_importer.BudgetTests.test_individual_setlist_limit
  Scenario: The per-setlist limit is enforced
    Given a candidate larger than the configured limit
    When it is imported
    Then it is rejected before staging

  @test:tests.test_importer.BudgetTests.test_total_cache_limit_preserves_active_and_reports_diagnostics @test:tests.test_importer.BudgetTests.test_protected_playback_reference_is_never_deleted
  Scenario: The total limit is enforced without evicting the active or referenced setlist
    Given a candidate that fits only if the active setlist were deleted
    When it is imported
    Then it is rejected with diagnostics and the active setlist remains

  @test:tests.test_importer.BudgetTests.test_minimum_free_space_reserve @test:tests.test_importer.BudgetTests.test_free_space_shrinking_during_import_is_detected
  Scenario: The free-space reserve holds before and during copying
    Given free space that is too low, or that shrinks while copying
    When the import runs
    Then it fails and staging is removed

  @test:tests.test_importer.BudgetTests.test_enospc_while_writing
  Scenario: A full filesystem is handled
    Given a write that fails with ENOSPC
    When the copy runs
    Then the import fails with "storage full" and staging is removed

  @test:tests.test_importer.BudgetTests.test_staging_counts_against_total_budget
  Scenario: Staging data counts against the budget
    Given an import in staging
    When cache usage is measured
    Then it includes the staged data

  @test:tests.test_importer.BudgetTests.test_obsolete_and_abandoned_data_reclaimed_before_rejecting @test:tests.test_importer.BudgetTests.test_previous_generation_evicted_to_make_room_but_never_active
  Scenario: Reclamation order is obsolete data, then the previous generation, never the active one
    Given a tight budget with obsolete data or a previous generation
    When an import needs room
    Then obsolete data goes first, then the previous generation

  @test:tests.test_importer.BoundedGrowthTests.test_many_distinct_setlists_keep_cache_bounded @test:tests.test_importer.BoundedGrowthTests.test_repeated_failed_imports_do_not_grow_cache @test:tests.test_importer.BoundedGrowthTests.test_retain_none_keeps_only_active
  Scenario: Repeated imports do not grow the cache
    Given 150 distinct setlists imported in sequence, or many failing imports
    When each completes
    Then at most two generations remain, no staging remains and usage stays under the limit

  @test:tests.test_m2_config_cli.M2ConfigTests.test_defaults_match_the_proposed_128gb_policy @test:tests.test_m2_config_cli.M2ConfigTests.test_rejects_unsafe_and_inconsistent_storage_settings @test:tests.test_m2_config_cli.M2ConfigTests.test_rejects_system_directories_and_overlap_with_source
  Scenario: Unsafe storage configuration is rejected
    Given unbounded retention, a total smaller than two setlists, or a system directory as the cache
    When configuration is loaded
    Then it is rejected


Feature: Activation boundaries

  @test:tests.test_ingest.ActivationBoundaryTests.test_insertion_during_playback_waits_then_activates_automatically_when_idle @test:tests.test_hid_m2.ControllerWithImportTests.test_import_during_playback_activates_automatically_when_idle_without_any_button
  Scenario: Insertion during playback waits and then activates automatically when idle
    Given a cue is playing and a new valid USB is inserted
    When the import waits for playback to end and completes
    Then the active setlist and playback are untouched until idle, then the new setlist is activated with cue 1 armed and nothing plays

  @test:tests.test_importer.ImportTests.test_import_is_gated_while_playback_is_active
  Scenario: No import I/O runs while playback is active
    Given playback is active
    When an import is requested
    Then nothing is staged or validated until playback is idle

  @test:tests.test_ingest.ActivationBoundaryTests.test_activate_is_refused_during_playback_and_pending_is_kept @test:tests.test_ingest.ActivationBoundaryTests.test_go_wins_the_race_over_a_ready_import @test:tests.test_ingest.ActivationBoundaryTests.test_activation_wins_the_race_then_go_plays_cue_one_of_the_new_setlist
  Scenario: GO and a ready import are serialised by the application lock
    Given a validated candidate and an operator GO at nearly the same time
    When GO is serialised first
    Then the cue plays to completion or STOP and the candidate activates at the next idle moment
    And when activation is serialised first the following GO plays cue 1 of the new setlist

  @test:tests.test_ingest.ActivationBoundaryTests.test_natural_completion_activates_a_pending_setlist_without_playing @test:tests.test_ingest.ActivationBoundaryTests.test_failed_idle_activation_keeps_the_active_setlist_and_does_not_loop @test:tests.test_ingest.ActivationBoundaryTests.test_identical_content_keeps_the_current_cue_position
  Scenario: A deferred setlist activates when playback becomes idle, never plays and never loops on failure
    Given a pending setlist and a cue that ends or is stopped
    When playback is idle
    Then the setlist is activated with cue 1 armed and nothing plays
    And a failed activation keeps the active setlist and is not retried in a loop
    And identical content keeps the current cue position

  @test:tests.test_ingest.ActivationBoundaryTests.test_new_insertion_supersedes_a_pending_candidate_without_leaking_space
  Scenario: A newer insertion replaces a pending candidate
    Given a pending setlist
    When another valid source is imported
    Then the pending data is discarded and the cache stays bounded

  @test:tests.test_m2_config_cli.TerminalM2Tests.test_activate_and_reload_route_through_injected_import_pipeline @test:tests.test_m2_config_cli.TerminalM2Tests.test_status_shows_import_pending_storage_and_warnings
  Scenario: RELOAD and ACTIVATE use the import pipeline and status is visible
    Given cache mode
    When the operator types RELOAD or ACTIVATE or STATUS
    Then the commands are delegated to the import pipeline and import, pending and storage state are shown
    (ACTIVATE remains only as a manual fallback; ordinary operation needs no terminal)


Feature: Rehearsal navigation contract

  @test:tests.test_state.RehearsalNavigationTests.test_navigation_moves_freely_one_step_and_never_plays_or_wraps @test:tests.test_state.RehearsalNavigationTests.test_reset_from_any_idle_cue_and_from_error @test:tests.test_state.RehearsalNavigationTests.test_navigation_cannot_interrupt_active_or_transitional_playback
  Scenario: NEXT, PREVIOUS and RESET navigate freely, never wrap, never play and never interrupt playback
    Given an armed setlist
    When the operator navigates forwards, backwards and resets
    Then each command moves exactly as specified, clamps at the ends and is ignored during playback

  @test:tests.test_state.RehearsalNavigationTests.test_repeat_one_cue_with_stop_or_previous_then_go @test:tests.test_state.RehearsalNavigationTests.test_repeat_a_sequence_of_cues
  Scenario: Individual cues and sequences of cues can be repeated
    Given a cue or a run of cues just played
    When the operator uses STOP, PREVIOUS and GO
    Then the same cue or sequence plays again from its beginning

  @test:tests.test_state.RehearsalNavigationTests.test_complete_state_navigation @test:tests.test_hid.RehearsalOverHidTests.test_complete_then_previous_replays_the_final_cue_and_reset_returns_to_start
  Scenario: COMPLETE accepts only PREVIOUS (final cue) and RESET
    Given the final cue completed
    When GO, NEXT, STOP, PREVIOUS and RESET are sent
    Then GO, NEXT and STOP are ignored, PREVIOUS arms the final cue and RESET arms the first

Feature: USB removal and offline operation

  @test:tests.test_ingest.AutomaticImportTests.test_removal_after_import_does_not_affect_active_setlist_or_restart @test:tests.test_ingest.LocalPlaybackTests.test_playback_uses_committed_cache_after_source_removal
  Scenario: Playback and restart need no USB device after import
    Given an imported setlist and a removed source
    When cues play, or Cue restarts
    Then audio plays from the local cache and the cached setlist is armed without playback

  @test:tests.test_m2_config_cli.SimulatedUsbCliTests.test_import_activates_then_restarts_from_cache_without_source_and_never_plays
  Scenario: The real CLI imports from a simulated USB and restarts from the cache silently
    Given the CLI in simulated USB mode
    When it imports, exits and restarts with an empty source
    Then the cached setlist is armed and nothing plays


Feature: Startup recovery and cleanup

  @test:tests.test_cache.FaultInjectionTests.test_restart_after_interruption_at_each_boundary_is_consistent @test:tests.test_cache.FaultInjectionTests.test_crash_never_selects_an_uncommitted_newer_generation
  Scenario: Interruption at any transaction boundary restores a consistent committed state
    Given a simulated power loss before staging, during copy, after copy, after validation, around publication, around the state commit and during cleanup
    When Cue restarts, twice
    Then exactly the committed generations remain, usable and unchanged by the second restart

  @test:tests.test_cache.RecoveryTests.test_missing_active_file_falls_back_to_previous @test:tests.test_cache.RecoveryTests.test_damaged_previous_is_dropped_active_kept @test:tests.test_cache.RecoveryTests.test_corrupt_manifest_triggers_fallback @test:tests.test_cache.RecoveryTests.test_checksum_verification_on_start_catches_bitflip
  Scenario: A damaged active setlist falls back to the previous one
    Given a missing, truncated, corrupt or (with checksum verification) altered active generation
    When Cue starts
    Then the previous generation becomes active and the recovery is reported

  @test:tests.test_cache.RecoveryTests.test_both_generations_unusable_gives_empty_with_diagnostics @test:tests.test_cache.RecoveryTests.test_corrupt_state_restores_nothing_and_deletes_nothing
  Scenario: With nothing usable Cue is EMPTY with diagnostics and deletes nothing it cannot account for
    Given both generations are damaged, or the committed state is corrupt
    When Cue starts
    Then no setlist is active and the diagnostics say why

  @test:tests.test_cache.RecoveryTests.test_abandoned_staging_and_orphans_removed_unexpected_left_alone @test:tests.test_cache.RecoveryTests.test_cleanup_never_follows_symbolic_links @test:tests.test_cache.RecoveryTests.test_delete_refuses_unmanaged_paths @test:tests.test_cache.LayoutTests.test_refuses_to_adopt_unrelated_directory_and_symlink_root
  Scenario: Cleanup removes only application-owned obsolete data
    Given abandoned staging, orphaned generations, unexpected entries and symbolic links in the cache
    When Cue starts
    Then staging and orphans are removed and unexpected or linked content is not followed or deleted

  @test:tests.test_cache.FaultInjectionTests.test_cleanup_failure_is_reported_and_retried @test:tests.test_cache.RetentionTests.test_activation_rotates_active_previous_and_removes_older
  Scenario: Cleanup is automatic, idempotent and retried
    Given a cleanup that fails once
    When cleanup runs again
    Then the data is removed and a warning was reported meanwhile


Feature: USB HID controller discovery and selection (M3, ADR 0009)

  @test:tests.test_hid.DiscoveryTests.test_connected_at_startup_is_ready_and_never_plays @test:tests.test_hid.DiscoveryTests.test_inserted_after_startup
  Scenario: A configured controller is found at startup or inserted later and never plays
    Given a configured controller connected at startup or inserted afterwards
    When it is discovered
    Then the controller is ready, its buttons work and nothing plays on its own

  @test:tests.test_hid.DiscoveryTests.test_removal_then_reconnect_on_a_different_event_path @test:tests.test_hid.DiscoveryTests.test_discovery_failure_is_reported_and_retried
  Scenario: Removal and reconnection are recovered even when the event device path changes
    Given a ready controller
    When it is unplugged and a device with the same identity appears on another event path
    Then the controller reports disconnected, then ready, and works again

  @test:tests.test_hid.DiscoveryTests.test_wrong_vendor_or_product_is_never_opened @test:tests.test_hid.DiscoveryTests.test_unrelated_keyboard_and_mouse_alongside_are_ignored
  Scenario: Unrelated keyboards and mice cannot control Cue
    Given a configured controller and other input devices
    When the other devices produce key events
    Then they are not opened, read or obeyed

  @test:tests.test_hid.DiscoveryTests.test_multiple_matching_devices_are_ambiguous_and_read_nothing @test:tests.test_hid.DiscoveryTests.test_name_and_serial_disambiguate @test:tests.test_hid.DiscoveryTests.test_composite_device_node_without_the_mapped_keys_is_not_used
  Scenario: Ambiguous matches are refused
    Given several devices matching the configured identity
    When none can be told apart safely
    Then the controller reports ambiguous and accepts no events from any of them

  @test:tests.test_hid.DiscoveryTests.test_permission_failure_is_visible_and_recovers @test:tests.test_hid.DiscoveryTests.test_grab_failure_does_not_accept_input_and_retries @test:tests.test_hid.DiscoveryTests.test_non_exclusive_diagnostic_mode_does_not_grab
  Scenario: Permission and exclusive-access failures are visible and accept no input
    Given a matching device that cannot be read or exclusively grabbed
    When the controller attaches
    Then the status says why, no commands are accepted and attachment is retried


Feature: USB HID input processing and mapping (M3, ADR 0010)

  @test:tests.test_hid.PressTrackerTests.test_edges @test:tests.test_hid.InputTests.test_press_commands_exactly_once_and_release_repeat_duplicates_do_not @test:tests.test_hid.InputTests.test_release_then_new_press_commands_again
  Scenario: Only intentional presses command, exactly once
    Given a mapped button
    When it is pressed, repeats, is duplicated, is released and pressed again
    Then each intentional press commands once and release, repeat and duplicate events never do

  @test:tests.test_hid.InputTests.test_four_buttons_map_to_existing_commands @test:tests.test_hid.InputTests.test_ignored_command_is_reported_not_forced @test:tests.test_hid.InputTests.test_unmapped_and_unsupported_events_do_nothing @test:tests.test_hid_config_cli.ControllerConfigTests.test_commands_are_restricted_to_the_hid_allowlist @test:tests.test_hid_config_cli.ControllerConfigTests.test_mapping_keys_are_validated_and_duplicates_rejected
  Scenario: Configured buttons issue only GO, STOP, NEXT and PREVIOUS
    Given a configured mapping
    When mapped, unmapped and unsupported events arrive
    Then only allowlisted existing commands are issued and the engine decides their effect

  @test:tests.test_hid.HeldButtonTests.test_button_held_at_startup_does_not_command_until_released_and_pressed_again @test:tests.test_hid.HeldButtonTests.test_button_held_during_reconnect_does_not_command @test:tests.test_hid.HeldButtonTests.test_events_queued_before_the_session_attaches_are_discarded_not_replayed @test:tests.test_hid.HeldButtonTests.test_press_arriving_before_snapshot_but_still_held_does_not_double_fire
  Scenario: Held buttons and stale events never command after connect or reconnect
    Given a button held, or events buffered, when the controller attaches
    When it becomes ready
    Then nothing is commanded until the button is released and pressed again

  @test:tests.test_hid.InputTests.test_syn_dropped_suppresses_input_until_resync_and_never_commands
  Scenario: Input synchronisation failure suppresses commands until resynchronised
    Given a ready controller
    When the kernel reports dropped events
    Then input is ignored until resynchronised, held keys stay unarmed and nothing is commanded by the recovery


Feature: USB HID controller and playback safety (M3, ADR 0009-0012)

  @test:tests.test_hid.PlaybackSafetyTests.test_repeated_go_never_creates_concurrent_playback @test:tests.test_hid.PlaybackSafetyTests.test_navigation_ignored_while_playing @test:tests.test_hid.PlaybackSafetyTests.test_playback_failure_does_not_advance_and_hid_cannot_retry_implicitly @test:tests.test_hid_mpv.HidWithRealMpvTests.test_connect_never_plays_then_go_plays_and_repeated_go_is_one_session @test:tests.test_hid_mpv.HidWithRealMpvTests.test_stop_rearms_the_same_cue_and_it_can_replay
  Scenario: Controller commands obey every existing playback rule
    Given an armed setlist and real mpv playback
    When the controller sends GO repeatedly, NEXT/PREVIOUS during playback and STOP
    Then there is one playback session, navigation is ignored, STOP re-arms the same cue and failures do not advance

  @test:tests.test_hid.PlaybackSafetyTests.test_disconnect_during_playback_does_not_interrupt_it @test:tests.test_hid.PlaybackSafetyTests.test_reconnect_after_disconnect_never_starts_playback_and_works_afterwards @test:tests.test_hid_mpv.HidWithRealMpvTests.test_disconnect_mid_playback_keeps_playing_reconnect_does_not_trigger_and_set_continues
  Scenario: Disconnect during playback and reconnect do not touch playback
    Given a cue playing from a controller command
    When the controller is unplugged and replugged with a button held
    Then the cue plays to its natural end, arms the next cue without playing it and the controller works afterwards

  @test:tests.test_hid.PlaybackSafetyTests.test_terminal_and_hid_commands_share_state_and_stay_serialised @test:tests.test_hid.LifecycleTests.test_status_changes_reach_terminal_listener_independently_of_playback @test:tests.test_hid_config_cli.TerminalControllerTests.test_status_shows_controller_independently_of_playback
  Scenario: Terminal and controller share one command boundary and status is independent of playback
    Given simultaneous terminal and controller GO commands
    When they race
    Then exactly one starts playback and controller state is reported separately from cue state


Feature: USB HID lifecycle and configuration (M3)

  @test:tests.test_hid.LifecycleTests.test_start_does_not_block_without_a_controller_and_terminal_still_works @test:tests.test_hid_config_cli.CliControllerTests.test_enabled_but_absent_controller_does_not_block_startup_or_the_terminal
  Scenario: A missing controller never blocks startup or the terminal
    Given a controller is enabled but not connected
    When Cue starts
    Then it starts, reports searching and the terminal works

  @test:tests.test_hid.LifecycleTests.test_shutdown_while_waiting_for_input_releases_handle_and_grab @test:tests.test_hid.LifecycleTests.test_shutdown_during_discovery @test:tests.test_hid.LifecycleTests.test_shutdown_stops_commands @test:tests.test_hid.RealEvdevHandleTests.test_full_adapter_over_real_handle_and_fd_balance
  Scenario: Shutdown releases the device and ends all controller threads
    Given a connected or searching controller
    When Cue shuts down
    Then the worker ends, the handle and exclusive grab are released and no later press acts

  @test:tests.test_hid.LifecycleTests.test_worker_failure_is_contained_and_retried @test:tests.test_hid.LifecycleTests.test_exception_from_the_app_is_contained @test:tests.test_hid.LifecycleTests.test_repeated_connect_disconnect_cycles_leak_no_threads_or_handles
  Scenario: Worker faults are contained and cycling leaks nothing
    Given a controller worker fault or many connect/disconnect cycles
    When they occur
    Then the application keeps running, handles are closed and no threads accumulate

  @test:tests.test_hid_config_cli.ControllerConfigTests.test_absent_section_keeps_m1_m2_configs_valid @test:tests.test_hid_config_cli.ControllerConfigTests.test_valid_configuration_resolves_codes_and_commands @test:tests.test_hid_config_cli.ControllerConfigTests.test_enabled_is_explicit @test:tests.test_hid_config_cli.ControllerConfigTests.test_enabled_requires_device_and_mappings @test:tests.test_hid_config_cli.ControllerConfigTests.test_device_ids_must_be_quoted_hex @test:tests.test_hid_config_cli.ControllerConfigTests.test_unknown_properties_backend_and_bounds_rejected
  Scenario: Controller configuration is explicit, validated and optional
    Given YAML with or without a controller section
    When it is loaded
    Then existing configurations stay valid and unsafe or ambiguous controller settings are rejected


Feature: USB HID controller alongside USB setlist import (M3)

  @test:tests.test_hid_m2.ControllerWithImportTests.test_import_activates_while_controller_connected_and_controller_then_plays_it @test:tests.test_hid_m2.ControllerWithImportTests.test_failed_import_leaves_controller_and_active_setlist_working
  Scenario: The controller keeps working through import and import failure
    Given a ready controller and an import pipeline
    When a setlist is imported, an import fails, or an import waits for playback
    Then the controller keeps operating and plays only from the committed cache


Feature: Controller rehearsal workflow and long-press gesture (M3)

  @test:tests.test_hid.RehearsalOverHidTests.test_navigate_repeat_a_cue_and_a_sequence_and_reset @test:tests.test_hid.RehearsalOverHidTests.test_navigation_buttons_cannot_interrupt_playback @test:tests.test_hid_config_cli.ControllerConfigTests.test_reset_is_allowed_as_a_dedicated_button_and_as_a_long_press
  Scenario: A rehearsal session needs no terminal
    Given a controller with GO, STOP, NEXT, PREVIOUS and a RESET mapping
    When the operator repeats cues and sequences, navigates and resets
    Then every step behaves as with the terminal and navigation never interrupts playback

  @test:tests.test_hid.GestureTrackerTests.test_short_press_issues_one_short_on_release_not_on_press @test:tests.test_hid.GestureTrackerTests.test_threshold_boundary_is_inclusive @test:tests.test_hid.GestureTrackerTests.test_repeats_and_duplicates_do_nothing_during_a_gesture @test:tests.test_hid.GestureTrackerTests.test_timeout_shrinks_to_the_deadline_and_other_buttons_stay_immediate @test:tests.test_hid.GestureControllerTests.test_short_press_is_exactly_one_previous_on_release @test:tests.test_hid.GestureControllerTests.test_long_press_issues_exactly_one_reset_at_the_threshold_and_release_is_silent @test:tests.test_hid.GestureControllerTests.test_reset_by_long_press_is_ignored_while_playing_and_never_starts_playback @test:tests.test_hid.GestureControllerTests.test_other_buttons_stay_immediate_and_gesture_free
  Scenario: Short and long presses of one button are told apart
    Given PREVIOUS (short) and RESET (long) share a button
    When it is tapped, or held for the threshold, with auto-repeats and duplicates
    Then a tap commands PREVIOUS once on release, a hold commands RESET once at the threshold and its release commands nothing

  @test:tests.test_hid.GestureTrackerTests.test_held_at_sync_never_starts_a_gesture_and_cancel_clears_one @test:tests.test_hid.GestureControllerTests.test_disconnect_during_a_gesture_cancels_it @test:tests.test_hid.GestureControllerTests.test_button_held_through_reconnect_or_startup_starts_no_gesture @test:tests.test_hid.GestureControllerTests.test_syn_dropped_during_a_gesture_cancels_it @test:tests.test_hid_config_cli.ControllerConfigTests.test_long_press_is_navigation_only_and_validated
  Scenario: Gestures are cancelled by recovery and never start from a held button
    Given an incomplete gesture, or a gesture button held at startup or reconnect
    When the device disconnects, resynchronises or reconnects
    Then no command is issued and gestures exist only for NEXT, PREVIOUS and RESET, never GO or STOP


Feature: Operational status publication (M5)

  @test:tests.test_contract.PlaybackContractTests.test_schema_and_runtime_identity @test:tests.test_contract.FixtureTests.test_fixtures_match_the_live_contract
  Scenario: Cue publishes a versioned operational state contract
    Given a running application
    When its snapshot is published
    Then the message carries a schema version, an application instance identifier, a sequence number and a monotonic timestamp
    And it matches the documented fixtures

  @test:tests.test_publisher.PublisherTests.test_heartbeat_advances_without_any_state_change @test:tests.test_publisher.PublisherTests.test_progress_updates_without_state_transitions
  Scenario: Heartbeats and progress are published without state changes
    Given an idle or a playing application
    When time passes with no state transition
    Then the sequence number and timestamp advance
    And playing progress is updated

  @test:tests.test_publisher.PublisherTests.test_concurrent_readers_never_observe_partial_json @test:tests.test_publisher.PublisherTests.test_no_temp_files_or_growth_across_many_publications
  Scenario: Readers never see partial or accumulating status
    Given several readers and thousands of publications
    When the status file is replaced
    Then every read is a complete message
    And exactly one status file exists and its size stays bounded

  @test:tests.test_contract.BoundsAndPrivacyTests.test_message_is_bounded_even_for_hostile_input @test:tests.test_contract.BoundsAndPrivacyTests.test_unicode_control_characters_and_undecodable_names_are_valid_json @test:tests.test_contract.BoundsAndPrivacyTests.test_no_absolute_paths_serials_or_secrets
  Scenario: The message is bounded, valid for any filename and free of paths and serials
    Given cue names with control characters, undecodable bytes and huge text
    When the message is built
    Then it is strict ASCII JSON below the size bound
    And it contains no absolute path or serial number

  @test:tests.test_contract.PlaybackContractTests.test_complete_does_not_present_the_final_cue_as_armed @test:tests.test_contract.PlaybackContractTests.test_stop_rearms_and_never_reports_paused
  Scenario: COMPLETE is not armed and STOP is not pause
    Given the final cue has completed, or a cue was stopped
    When the state is published
    Then COMPLETE shows no armed cue and no next cue
    And a stopped cue is READY and armed, never paused

  @test:tests.test_ingest.FailedImportVisibilityTests.test_rejected_import_with_older_cache_survives_removal_and_is_cleared_by_success
  Scenario: A rejected USB setlist stays visible while the old cache remains active
    Given a valid cached setlist and an invalid USB setlist
    When the import fails and the stick is removed
    Then the failure and the retained setlist are still reported this session
    And a later successful or identical import clears it

  @test:tests.test_contract.SetlistAndImportContractTests.test_restart_forgets_outcome_and_does_not_claim_confirmation
  Scenario: After a restart a restored cache is not proof of a successful import
    Given a restart with a cached setlist
    When the first status is published
    Then no import outcome is claimed and the setlist is not marked confirmed

  @test:tests.test_presentation.ReadinessTests.test_armed_cue_is_not_readiness @test:tests.test_presentation.ReadinessTests.test_missing_controller_is_visible_but_not_blocking @test:tests.test_presentation.ReadinessTests.test_failed_import_with_retained_cache_is_a_warning_naming_the_retained_setlist
  Scenario: Operator readiness is separate from the engine state
    Given an armed cue with a missing audio interface, a missing controller or a failed import
    When readiness is assessed
    Then each condition is visible and readiness is not READY
    And no GO restriction is added

  @test:tests.test_presentation.FreshnessTests.test_heartbeat_keeps_it_live_and_silence_makes_it_stale_after_two_seconds @test:tests.test_presentation.FreshnessTests.test_crash_residue_is_stale_on_first_sight_by_the_same_host_clock @test:tests.test_status_view.HeadlessProcessTests.test_sigkill_leaves_the_file_but_the_consumer_detects_staleness_within_the_threshold
  Scenario: Consumers detect stale state
    Given a consumer showing READY or PLAYING
    When heartbeats stop, or Cue is killed leaving the last file
    Then the consumer reports a lost connection within two seconds

  @test:tests.test_presentation.FreshnessTests.test_incompatible_version @test:tests.test_presentation.DecodeTests.test_invalid_payloads @test:tests.test_presentation.FreshnessTests.test_new_application_instance_is_adopted_even_with_a_lower_sequence @test:tests.test_presentation.FreshnessTests.test_graceful_shutdown_is_not_ready_even_while_fresh
  Scenario: Consumers handle versions, invalid data, restarts and shutdown
    Given unsupported, invalid, oversized, restarted and shutting-down status
    When the consumer interprets it
    Then it reports incompatible, invalid, a new instance or shutting down and never ready

  @test:tests.test_status_view.FollowerTests.test_consumer_starts_before_cue_then_follows_it_and_survives_restarts_and_a_crash @test:tests.test_status_view.FollowerTests.test_several_simultaneous_consumers_and_a_killed_consumer
  Scenario: The terminal dashboard starts at any time, reconnects and tolerates other consumers
    Given the dashboard started before Cue
    When Cue starts, plays, restarts and crashes
    Then the dashboard follows each change and reconnects without a restart
    And several or killed dashboards do not affect publication

  @test:tests.test_status_view.ReadOnlyBoundaryTests.test_the_dashboard_imports_nothing_that_can_touch_playback_hardware_or_storage @test:tests.test_status_view.ReadOnlyBoundaryTests.test_the_dashboard_has_no_command_input @test:tests.test_status_view.RenderTests.test_terminal_control_sequences_in_filenames_cannot_reach_the_terminal
  Scenario: The dashboard is strictly read-only
    Given the terminal dashboard
    When it runs
    Then it imports no application, audio, controller, cache or playback module and accepts no commands
    And terminal control characters in cue names never reach the terminal

  @test:tests.test_publisher.PublisherTests.test_missing_directory_fails_quietly_then_recovers_without_restart @test:tests.test_publisher.PublisherTests.test_write_failure_leaves_no_temp_file_and_keeps_the_last_good_message @test:tests.test_publisher.RealPlaybackUnaffectedTests.test_real_mpv_null_playback_completes_while_publication_fails
  Scenario: Publication failures never interrupt playback and recover without a restart
    Given a status file that cannot be written
    When cues play and the problem is later fixed
    Then playback is unaffected, failures are logged at a bounded rate and publication resumes by itself

  @test:tests.test_publisher.PublisherTests.test_a_stalled_application_stops_the_heartbeat_instead_of_republishing_old_state @test:tests.test_publisher.PublisherTests.test_publisher_never_holds_the_application_lock_while_writing
  Scenario: A stalled application is not shown as fresh
    Given an application that cannot deliver a snapshot
    When the publisher runs
    Then it writes nothing new and never writes while holding the application lock

  @test:tests.test_publisher.PublisherTests.test_cue_semantics_are_identical_with_and_without_a_busy_publisher @test:tests.test_status_view.HeadlessProcessTests.test_restart_publishes_a_new_instance_and_never_starts_playback
  Scenario: Status publication does not change cue behaviour and a restart never plays
    Given the same command and event sequence with and without publication
    When it is applied
    Then the same states result, nothing plays automatically and a restart starts no playback

  @test:tests.test_config.StatusSectionTests.test_existing_configuration_without_a_status_section_is_valid @test:tests.test_deploy.UnitTests.test_runtime_directory_is_volatile_systemd_owned_and_readable_by_local_consumers
  Scenario: Existing configurations keep working and the runtime directory is owned by systemd
    Given an appliance configuration from before M5
    When the new version starts under the updated unit
    Then status is published to the runtime directory without any configuration change

  @test:tests.test_publisher.LifecycleIsolationTests.test_startup_proceeds_when_the_first_write_never_completes @test:tests.test_publisher.LifecycleIsolationTests.test_stop_is_bounded_when_the_write_is_stalled_and_the_final_snapshot_follows_on_release @test:tests.test_publisher.LifecycleIsolationTests.test_application_shutdown_reaches_playback_cleanup_with_a_stalled_publisher @test:tests.test_publisher.LifecycleIsolationTests.test_an_operational_state_is_never_published_after_a_shutting_down_state
  Scenario: A stalled status write never delays startup or shutdown
    Given the publisher's filesystem write never returns
    When Cue starts, runs and shuts down
    Then lifecycle calls return at once, waits are bounded and playback cleanup is reached
    And an operational state is never published after a shutting-down one

  @test:tests.test_presentation.StrictValidationTests.test_reproduced_progress_string_is_invalid_not_a_render_crash @test:tests.test_presentation.StrictValidationTests.test_reproduced_bad_timestamp_and_missing_health_fields_are_invalid_not_ready @test:tests.test_presentation.StrictValidationTests.test_bad_types_and_ranges @test:tests.test_status_view.SafeRenderTests.test_once_exits_3_for_every_kind_of_invalid_file
  Scenario: Malformed status is invalid, never ready and never a crash
    Given messages with wrong types, ranges, enumerations, NaN or missing health fields
    When a consumer decodes them
    Then they are INVALID STATUS, --once exits 3 and the dashboard keeps running

  @test:tests.test_presentation.FreshnessHistoryTests.test_replay_of_a_stale_snapshot_after_garbage_does_not_revive_it @test:tests.test_presentation.FreshnessHistoryTests.test_a_genuinely_newer_message_after_garbage_restores_live @test:tests.test_presentation.FreshnessHistoryTests.test_a_remote_consumer_with_an_unrelated_clock_follows_receipt_time_only
  Scenario: Garbage between messages cannot revive a stale snapshot
    Given a valid status that became stale, then an invalid message
    When the old status is replayed
    Then it stays stale until a newer sequence or a new instance arrives

  @test:tests.test_contract.PrivacyTests.test_controller_permission_denied_and_ambiguous_are_summarised_not_copied @test:tests.test_contract.PrivacyTests.test_playback_errors_never_carry_paths_but_stay_meaningful @test:tests.test_contract.PrivacyTests.test_every_free_text_source_set_to_a_path_never_reaches_the_message @test:tests.test_ingest.PathLeakingValidationTests.test_status_names_the_file_not_the_path_and_the_journal_keeps_the_detail
  Scenario: Published diagnostics contain no internal paths and the journal keeps the detail
    Given controller, playback, import, cache and audio diagnostics that contain paths
    When the status is published
    Then it carries summaries and bare file names only
    And the original text remains in the journal

  @test:tests.test_publisher.TargetSafetyTests.test_persistent_storage_is_refused_with_a_clear_reason @test:tests.test_publisher.TargetSafetyTests.test_an_unrelated_file_is_never_overwritten @test:tests.test_status_view.HeadlessProcessTests.test_publication_can_be_disabled
  Scenario: Status is confined to volatile storage and never overwrites foreign files
    Given a status destination on persistent storage or naming an unrelated file
    When Cue starts
    Then publication is disabled with a logged reason and Cue is otherwise unaffected

  @test:tests.test_presentation.SetlistStatusTests.test_import_in_progress_leaves_the_older_setlist_in_use_and_is_not_an_activation @test:tests.test_presentation.SetlistStatusTests.test_failed_replacement_after_a_confirmed_import_keeps_the_earlier_confirmation @test:tests.test_contract.PrivacyTests.test_the_connected_controller_state_is_not_yet_available
  Scenario: Setlist and controller readiness are never overstated
    Given an import in progress, a pending or failed replacement, or a controller that is only connected
    When readiness is shown
    Then no activation is implied and the controller is not available before ready

  @test:tests.test_presentation.NumericBoundsTests.test_decode_never_raises_for_oversized_integers_and_returns_invalid @test:tests.test_presentation.NumericBoundsTests.test_the_dashboard_exits_3_without_a_traceback @test:tests.test_presentation.NumericBoundsTests.test_the_consumer_survives_and_recovers_after_an_oversized_value
  Scenario: Oversized numbers are invalid status, not an exception
    Given a status whose numeric fields hold integers beyond float range
    When a consumer decodes it
    Then it is INVALID STATUS, the dashboard exits 3 without a traceback and recovers on the next valid message

  @test:tests.test_presentation.AcceptedStateOrderingTests.test_reordered_older_message_never_replaces_the_newest_accepted_state @test:tests.test_presentation.AcceptedStateOrderingTests.test_invalid_then_duplicate_within_the_freshness_window_stays_invalid @test:tests.test_presentation.AcceptedStateOrderingTests.test_invalid_then_a_genuinely_newer_sequence_recovers_with_that_payload
  Scenario: Older or duplicate messages change nothing and cannot revive an invalidated display
    Given READY, PLAYING and a reordered READY, or a malformed message followed by a duplicate
    When the consumer interprets them
    Then PLAYING stays displayed, and INVALID STATUS persists until a strictly newer sequence

  @test:tests.test_publisher.PreflightIsolationTests.test_a_stalled_preflight_does_not_delay_startup_commands_or_shutdown @test:tests.test_publisher.PreflightIsolationTests.test_each_filesystem_check_is_individually_isolated @test:tests.test_publisher.PreflightIsolationTests.test_an_unsafe_destination_never_begins_publication @test:tests.test_publisher.PreflightIsolationTests.test_main_runs_no_status_filesystem_check_itself
  Scenario: Status filesystem preflight never blocks the appliance
    Given a stalled, failing or unsafe preflight
    When Cue starts, plays and shuts down
    Then startup, commands, playback and shutdown proceed and nothing is published unless preflight succeeded


Feature: Audio inspection failures and appliance controller permissions (M7A)

  @test:tests.test_audio.Lifecycle.test_transient_inspection_failure_does_not_abort_playback @test:tests.test_audio.Lifecycle.test_playback_on_a_fallback_discovered_interface_survives_sysfs_eio @test:tests.test_audio.Lifecycle.test_unreadable_second_interface_does_not_abort_playback_on_the_first
  Scenario: Incomplete audio discovery does not interrupt active playback
    Given a cue is playing through a USB interface
    When the ALSA or sysfs tree cannot be read for a reason other than absence
    Then the cue keeps playing and the audio status is "cannot inspect", never "disconnected"

  @test:tests.test_audio.Lifecycle.test_one_unreadable_interface_never_selects_the_other @test:tests.test_audio.Lifecycle.test_unreadable_tree_blocks_go_without_state_change @test:tests.test_audio.Lifecycle.test_sysfs_fallback_errors_are_indeterminate_never_absent
  Scenario: Incomplete discovery never selects another interface and refuses GO
    Given two USB interfaces of which one cannot be inspected
    When GO is pressed
    Then GO is rejected before any state change and no audio starts, including after discovery recovers

  @test:tests.test_audio.Lifecycle.test_interface_lost_during_playback_then_recovery @test:tests.test_audio.Lifecycle.test_missing_tree_is_real_absence_not_a_transient_fault @test:tests.test_audio.Lifecycle.test_sysfs_entry_really_gone_is_absence
  Scenario: Actual interface loss still terminates the affected session
    Given a cue is playing through a USB interface
    When the interface really disappears, including after an earlier unreadable period
    Then the session ends as an error, the cue stays selected and nothing resumes

  @test:tests.test_contract.PeripheralContractTests.test_indeterminate_audio_is_published_distinctly_from_absence @test:tests.test_contract.PeripheralContractTests.test_indeterminate_audio_while_playing_keeps_the_playback_state @test:tests.test_presentation.ReadinessTests.test_indeterminate_audio_is_reported_as_uncertain_not_as_disconnected @test:tests.test_presentation.ReadinessTests.test_a_v1_message_without_the_optional_field_is_still_valid_and_conservative @test:tests.test_status_view.RenderTests.test_indeterminate_audio_is_shown_as_uncertain
  Scenario: Indeterminate inspection is communicated accurately
    Given the audio interfaces cannot be inspected
    When the status is published and shown
    Then it says Cue cannot inspect them, never that none is connected, the running cue stays PLAYING and older consumers stay blocking

  @test:tests.test_deploy.ControllerRuleTests.test_failed_reload_is_reported_and_retried @test:tests.test_deploy.ControllerRuleTests.test_failed_trigger_is_reported_and_retried @test:tests.test_deploy.ControllerRuleTests.test_failed_removal_operations_are_retried @test:tests.test_deploy.ControllerRuleTests.test_interrupted_install_and_removal_converge_on_the_next_run
  Scenario: Failed installer operations recover on the next execution
    Given the managed udev rule was written or removed but reload or trigger failed or was interrupted
    When the installer is run again
    Then udev is reloaded and re-triggered, whatever the state of the rule file

  @test:tests.test_deploy.ControllerRuleTests.test_valid_identifiers_are_normalised_exactly_as_the_application_reads_them @test:tests.test_deploy.ControllerRuleTests.test_disabled_absent_and_placeholder_controllers_remove_the_managed_rule @test:tests.test_deploy.ControllerRuleTests.test_invalid_configuration_never_masquerades_as_disabled @test:tests.test_deploy.ControllerRuleTests.test_unrelated_rule_files_are_never_modified
  Scenario: Valid controller identifiers are interpreted consistently
    Given controller ids in any form the application accepts
    When the installer generates the managed rule
    Then it grants exactly the normalised ids, removes the rule only for disabled, absent or placeholder configuration, and leaves it unchanged for an invalid one


Feature: Dedicated Android display device (V1, PR 16, ADR 0032)

  The JVM scenarios are decisions over a fake device-policy port: they are not evidence about the ZenPad. Physical results
  are the M8b rows in docs/ACCEPTANCE.md (run on 2026-12-20; D2 and G were not run).

  @test:tests.test_android.JvmTests.test_the_java_unit_tests_pass
  Scenario: An unmanaged display stays an ordinary read-only display
    Given Cue Display is installed on a device where it is not the device owner
    When the screen becomes visible
    Then no lock-task session is started and the status presentation is unchanged

  @test:tests.test_android.JvmTests.test_the_java_unit_tests_pass
  Scenario: Device ownership alone never locks the screen
    Given Cue Display is the device owner and dedicated mode was never enabled
    When the screen becomes visible
    Then the screen is not locked to the application

  @test:tests.test_android.JvmTests.test_the_java_unit_tests_pass
  Scenario: Dedicated mode needs a configured and tested maintenance escape
    Given no maintenance PIN, an untested one, or no authorised maintenance session
    When dedicated mode is requested
    Then it is refused and no policy is applied

  @test:tests.test_android.JvmTests.test_the_java_unit_tests_pass
  Scenario: A policy that fails half way never leaves a half applied kiosk
    Given Android refuses the persistent HOME activity or the lock-task authorisation
    When dedicated mode is enabled
    Then every applied policy is rolled back and the display stays ordinary

  @test:tests.test_android.JvmTests.test_the_java_unit_tests_pass
  Scenario: Maintenance needs a local PIN, is rate limited and ends with the boot
    Given a PIN chosen on the device, wrong attempts and a reboot
    When the operator tries to enter maintenance
    Then wrong PINs are refused with a growing bounded delay and a session from another boot is void

  @test:tests.test_android.JvmTests.test_the_java_unit_tests_pass
  Scenario: An authorised maintenance session leaves lock task and is not locked over
    Given dedicated mode is enabled and an authorised maintenance session is active
    When the screen becomes visible or the reader recovery ends the process
    Then lock-task mode is left, no relaunch is scheduled over the session and no loop is possible

  @test:tests.test_android.JvmTests.test_the_java_unit_tests_pass
  Scenario: Reader recovery restores the dedicated lock and shows no cached state
    Given dedicated mode is enabled and the accessory reader could not be stopped
    When the process ends and starts again
    Then lock-task mode is re-entered and the new process shows no cached READY

  @test:tests.test_android.JvmTests.test_the_java_unit_tests_pass
  Scenario: Hiding is allowlisted, batched, journalled and fully reversible
    Given an allowlist containing ordinary, absent, protected and already hidden packages
    When a batch is applied and later restored
    Then only listed ordinary packages are hidden, a failure restores the batch and restoration returns exactly what Cue hid

  @test:tests.test_android.JvmTests.test_the_java_unit_tests_pass
  Scenario: Deprovisioning restores everything before ownership is relinquished
    Given hidden packages, dedicated policies and device ownership
    When the operator removes the device owner
    Then ownership is relinquished last and only when every earlier step succeeded

  @test:tests.test_android_provisioning.PreflightIsReadOnly.test_it_runs_and_sends_only_inspection_commands @test:tests.test_android_provisioning.PreflightIsReadOnly.test_the_script_has_no_mutating_adb_verb_and_refuses_unknown_commands
  Scenario: The provisioning preflight changes nothing on the tablet
    Given a tablet attached over ADB
    When the preflight runs
    Then only inspection commands are sent and nothing is installed, changed or restarted

  @test:tests.test_display_parity.AndroidIdentity.test_dedicated_mode_components_are_inert_and_least_privilege @test:tests.test_android_provisioning.GovernanceDoesNotMove.test_the_host_adapter_and_core_are_not_touched_by_dedicated_mode
  Scenario: Dedicated mode adds no permission, no command interface and no path to Cue
    Given the application manifest and sources
    When they are reviewed
    Then there are no permissions, one device-admin receiver without logic, an unexported maintenance screen and no write path to the host

  @test:tests.test_android.JvmTests.test_the_java_unit_tests_pass
  Scenario: An expired maintenance session cannot run any privileged action
    Given a maintenance session that expired, ended or belongs to another boot, and a screen or confirmation drawn while it was valid
    When a privileged action is confirmed or pressed
    Then it is refused at execution time with no policy call and no write, and the menu and confirmations are withdrawn at expiry

  @test:tests.test_android.JvmTests.test_the_java_unit_tests_pass
  Scenario: Persistence failures are reported and never leave the tablet less recoverable
    Given a PIN, session, journal entry or dedicated flag that cannot be saved, or a torn write
    When the operation runs
    Then nothing is granted or changed on the strength of unsaved state, the journal is written before any package is hidden and a failed rollback is reported with what is outstanding

  @test:tests.test_android.JvmTests.test_the_java_unit_tests_pass
  Scenario: Rollback and restoration are truthful and retryable
    Given a policy or package that Android did not really change, a lock-task that did not end or ownership that is still there
    When rollback, restoration or deprovisioning reports its result
    Then partial results name what is outstanding, journal entries stay until verified, repeats are idempotent and nothing is called unmanaged unless it is

  @test:tests.test_android.JvmTests.test_the_java_unit_tests_pass
  Scenario: The dedicated state separates what was asked for from what is observable
    Given the dedicated flag with or without ownership, permission, the HOME component, a reconcile outcome and an actual lock
    When the state is evaluated
    Then it is off, requested, operational, maintenance or degraded with the named problems, and a degraded kiosk is neither started nor released by a failed reconcile alone

  @test:tests.test_android.JvmTests.test_the_java_unit_tests_pass
  Scenario: Reader recovery is bounded without losing the PR 14 behaviour
    Given repeated stuck-reader recoveries inside a minute and a bookkeeping store that may fail
    When the recovery plan is decided
    Then ordinary recovery still ends and relaunches the process, repeats are held visibly instead of looping and a failing store never blocks recovery

  @test:tests.test_android_provisioning.RecoveryReceiverIsNarrow.test_it_accepts_no_parameter_and_only_resets_the_credential @test:tests.test_android_provisioning.RecoveryReceiverIsNarrow.test_the_manifest_gates_it_and_requests_no_permission_itself @test:tests.test_display_parity.AndroidIdentity.test_dedicated_mode_components_are_inert_and_least_privilege
  Scenario: The ADB-assisted PIN recovery is closed by default and resets only the credential
    Given the recovery receiver protected by the ADB-shell permission
    When it is reviewed and exercised on the JVM
    Then it is disabled in the manifest, closes itself after use, states its real permission boundary (android.permission.DUMP is not ADB-only), takes no parameter, sets no PIN, clears only the credential, its session and its lock-out and keeps the dedicated flag, the hiding journal and every policy

  @test:tests.test_android.JvmTests.test_the_java_unit_tests_pass
  Scenario: A repaired configuration replaces a stale reconcile failure
    Given dedicated mode whose policy reconcile failed and a device in the degraded state
    When the operator disables and re-enables dedicated mode after fixing the cause
    Then the flag and the outcome are saved together, the state returns to requested without a restart, lock-task can be entered again, a failed repair keeps its failure and a failed save is a failed repair

  @test:tests.test_android.JvmTests.test_the_java_unit_tests_pass
  Scenario: A partial restoration with a failed journal write is reported as both
    Given a restoration in which one package cannot be restored and the journal cannot be written
    When the result is reported
    Then it names the restored package, the package still hidden and the journal failure, keeps every journal entry and the retry completes

  @test:tests.test_display_stable_port.StablePathFromSysfs.test_the_same_physical_port_has_one_name_whatever_the_bus_number @test:tests.test_display_stable_port.StablePortAdapter.test_a_swapped_bus_number_still_finds_the_display @test:tests.test_display_stable_port.StablePortUdevRule.test_the_patterns_select_exactly_one_physical_port
  Scenario: The display is found at the same physical port when the kernel renumbers the USB buses
    Given the display port configured by its stable name (PCI function and port chain)
    When the kernel names the controller bus 2 in one boot and bus 1 in another
    Then the same physical port is selected in both, and the generated udev rule matches the controller and the port chain and not the bus number

  @test:tests.test_display_stable_port.StablePortAdapter.test_another_controller_with_the_same_bus_name_is_never_used @test:tests.test_display_stable_port.StablePortAdapter.test_a_device_with_no_stable_name_is_never_used_by_a_stable_configuration @test:tests.test_display_stable_port.StablePortConfiguration.test_malformed_or_hostile_values_are_refused @test:tests.test_display_stable_port.StablePathFromSysfs.test_unsupported_layouts_have_no_stable_name
  Scenario: The stable port name fails closed and never widens the pairing boundary
    Given the display port configured by its stable name
    When a device with the same bus-port name sits on another controller, has no stable name, or the name is malformed or unsupported
    Then it is never negotiated with or opened and a malformed name is refused with a message naming both accepted forms

  @test:tests.test_display_stable_port.StablePortAdapter.test_the_legacy_form_misses_it_which_is_defect_d3 @test:tests.test_display_stable_port.StablePortUdevRule.test_the_legacy_form_is_unchanged @test:tests.test_display_stable_port.StablePortConfiguration.test_both_forms_are_accepted
  Scenario: The bus-numbered port name keeps its previous meaning
    Given an existing display configuration naming the port as bus-port
    When the adapter selects the display and the udev rule is generated
    Then the behaviour is unchanged from before the stable form existed
