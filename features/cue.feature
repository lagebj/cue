# Canonical behavioural specification for Cue (M1 playback, M2 USB import and cache).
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

  @test:tests.test_ingest.ActivationBoundaryTests.test_insertion_during_playback_waits_then_requires_explicit_activate
  Scenario: Insertion during playback pauses the import and requires explicit ACTIVATE
    Given a cue is playing and a new valid USB is inserted
    When the import is held until playback is idle and completes
    Then the setlist is reported pending and the active setlist is unchanged
    And ACTIVATE switches to it without starting any audio

  @test:tests.test_importer.ImportTests.test_import_is_gated_while_playback_is_active
  Scenario: No import I/O runs while playback is active
    Given playback is active
    When an import is requested
    Then nothing is staged or validated until playback is idle

  @test:tests.test_ingest.ActivationBoundaryTests.test_activate_is_refused_during_playback_and_pending_is_kept @test:tests.test_ingest.ActivationBoundaryTests.test_go_wins_the_race_over_a_ready_import
  Scenario: GO and a ready import are serialised; GO wins and activation waits
    Given a validated candidate and an operator GO at nearly the same time
    When both reach the application
    Then activation is refused while playback is active and the candidate stays pending

  @test:tests.test_ingest.ActivationBoundaryTests.test_natural_completion_does_not_activate_a_pending_setlist
  Scenario: Natural completion never activates a pending setlist
    Given a pending setlist and a cue that ends naturally
    When the next cue is armed
    Then the active setlist is unchanged and still pending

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
