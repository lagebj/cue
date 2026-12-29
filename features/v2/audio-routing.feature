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

  @status:implemented @spec:A07 @spec:SP-20 @adr:0019 @test:tests.test_schedule_routing.AdmissionTests.test_25_26_27_each_bus_alone_and_both_buses_on_a_two_bus_profile @test:tests.test_schedule_routing.RenderedEvidenceTests.test_27_simultaneous_buses_are_independent_with_no_hidden_mixing @test:tests.test_schedule_routing.RenderedEvidenceTests.test_26_bus_b_alone_uses_only_its_own_channels
  Scenario: Imported and generated audio play simultaneously on independent stereo buses
    Given a composite cue with an imported stereo sample and an approved atmospheric layer
    When the operator presses GO
    Then the sample plays on Bus A and the atmosphere on Bus B

  @status:implemented @spec:A11 @spec:SP-23 @adr:0019 @test:tests.test_schedule_routing.AdmissionTests.test_28_unsupported_routing_refuses_the_whole_cue_before_any_audio @test:tests.test_schedule_lifecycle.RoutingLifecycleTests.test_28_unsupported_routing_refuses_before_any_state_change_or_sound @test:tests.test_schedule_command_boundary.F07CommandBoundaryTests.test_generic_go_with_unavailable_routing_changes_nothing @test:tests.test_schedule_command_boundary.F07CommandBoundaryTests.test_generic_go_with_invalid_assets_changes_nothing @test:tests.test_schedule_command_boundary.F08SnapshotTests.test_replacement_and_mutation_after_admission_render_exactly_the_admitted_snapshot @test:tests.test_schedule_command_boundary.F09RouteTests.test_the_admitted_route_is_canonical_and_immutable_and_is_what_executes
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

  @status:implemented @spec:A11 @spec:SP-20 @adr:0019 @test:tests.test_schedule_routing.AdmissionTests.test_29_ambiguous_and_30_indeterminate_and_unavailable_devices_refuse @test:tests.test_schedule_routing.DeviceEventSemanticsTests.test_32_an_unrelated_additional_device_is_not_a_loss @test:tests.test_schedule_routing.DeviceEventSemanticsTests.test_31_a_reading_that_no_longer_lists_the_bound_device_is_a_loss @test:tests.test_schedule_lifecycle.RoutingLifecycleTests.test_29_30_ambiguous_indeterminate_and_missing_devices_refuse_go @test:tests.test_schedule_lifecycle.RoutingLifecycleTests.test_31_device_loss_ends_the_session_with_an_error_and_recovery_starts_nothing @test:tests.test_schedule_lifecycle.RoutingLifecycleTests.test_32_an_additional_unrelated_device_does_not_interrupt_playback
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

  # V3 (2026-12-26): ADR 0022 Accepted by the owner; implemented against generated fixtures and the real ffmpeg and mpv
  # (traceability: ADR 0022, ADR 0003, A13, SP-22, investigation I11 loudness part, docs/INVESTIGATIONS-I11.md; technology ADR 0035 is Accepted (software architecture decision only; hardware and listening qualification are NOT RUN) and is deliberately
  # not tagged here). The physical listening procedure A13 is the separate hardware scenario below and is NOT RUN.
  @status:implemented @requires-hardware @spec:A13 @spec:SP-22 @adr:0022 @test:tests.test_normalization.GainRule.test_the_three_required_examples @test:tests.test_normalization.GainRule.test_never_positive_over_a_wide_sweep_of_valid_inputs_and_policies @test:tests.test_loudness.ReferenceSignals.test_known_waveforms_match_their_documented_references_within_tolerance @test:tests.test_loudness.ReferenceSignals.test_silence_near_silence_and_too_short_are_unmeasurable_with_no_numbers @test:tests.test_normalization_import.RealAnalysis.test_enabled_import_pins_measured_gains_and_leaves_audio_untouched
  Scenario: Attenuation-only normalisation never amplifies
    Given the policy is enabled with a configured target loudness and true-peak ceiling
    When a loud sample, a quiet sample and a silent sample are analysed
    Then the loud sample gets a negative gain, the quiet sample 0 dB and the silent sample is flagged unmeasurable
    And the original file digest is unchanged

  @status:implemented @spec:A13 @spec:SP-22 @adr:0022 @test:tests.test_normalization.GainRule.test_the_stricter_constraint_wins_and_exact_boundaries_need_no_gain @test:tests.test_normalization.GainRule.test_rounding_goes_toward_more_attenuation_never_over_the_ceiling @test:tests.test_normalization.GainRule.test_invalid_numbers_are_rejected_never_coerced @test:tests.test_normalization.Decisions.test_unmeasurable_failed_and_missing_never_become_unity_or_numbers
  Scenario: The gain is the stricter of the loudness and true-peak limits and invalid numbers are never coerced
    Given a target of -18 LUFS and a ceiling of -2 dBTP
    When measurements of -12 LUFS with -0.5 dBTP, -23 LUFS with -5 dBTP and -20 LUFS with -0.5 dBTP are decided
    Then the gains are -6 dB, 0 dB and -1.5 dB
    And a missing, NaN or infinite measurement never produces a gain or a number

  @status:implemented @spec:A13 @spec:SP-22 @adr:0022 @test:tests.test_normalization_playback.RealAmplitude.test_the_rendered_level_drops_by_the_pinned_gain_and_unity_is_untouched @test:tests.test_normalization_playback.RealAmplitude.test_attenuated_then_unity_then_attenuated_and_the_reverse_never_inherit_the_previous_cue @test:tests.test_normalization_playback.RealAmplitude.test_one_gain_applies_to_both_channels_so_the_balance_is_preserved @test:tests.test_normalization_playback.RealAmplitude.test_the_source_file_is_not_modified_by_playback @test:tests.test_normalization_playback.Argv.test_attenuation_adds_exactly_one_flag_and_nothing_else
  Scenario: The pinned gain is applied through the existing player to both channels and to nothing else
    Given an enabled policy and cues with different effective gains
    When the cues play in any order through the real player
    Then the rendered digital amplitude is lowered by exactly the pinned gain, never raised
    And the left-right balance and the source file are unchanged
    And a unity cue played after an attenuated cue, and the reverse, inherits nothing

  @status:implemented @spec:A13 @spec:SP-22 @adr:0022 @adr:0003 @test:tests.test_normalization_playback.Gate.test_disabled_policy_uses_the_legacy_two_argument_play_call @test:tests.test_normalization_playback.Argv.test_unity_is_byte_identical_to_the_legacy_command_line @test:tests.test_normalization_import.Disabled.test_disabled_policy_measures_nothing_stores_nothing_and_changes_nothing @test:tests.test_normalization_config.YamlModel.test_an_existing_configuration_without_the_section_means_unity @test:tests.test_normalization_config.YamlModel.test_every_shipped_example_is_still_valid_and_disabled @test:tests.test_mpv_integration.MpvIntegrationTests.test_level_is_pinned_at_unity_gain
  Scenario: A disabled or omitted policy measures nothing and keeps the unity command line
    Given an existing configuration without a normalization section
    When a USB setlist is imported and a cue is played
    Then nothing is measured or stored and the player command line is exactly the unity one

  @status:implemented @spec:A13 @adr:0022 @test:tests.test_normalization_import.RealAnalysis.test_silence_refuses_the_whole_candidate_and_keeps_the_active_setlist_playable @test:tests.test_normalization_import.RealAnalysis.test_corrupt_unsupported_and_short_material_each_refuse_with_their_own_reason @test:tests.test_normalization_import.RealAnalysis.test_a_deliberate_bypass_makes_unmeasurable_material_playable_without_claiming_a_peak @test:tests.test_normalization_playback.Gate.test_each_refusing_state_blocks_go_and_names_the_reason_and_the_cue_stays_armed @test:tests.test_normalization_playback.Gate.test_enabled_without_a_plan_refuses_go_and_changes_nothing
  Scenario: An enabled policy that cannot be satisfied refuses activation visibly and never plays unverified
    Given an enabled policy and a candidate setlist containing silent, corrupt or unsupported material
    When the candidate is imported
    Then it is not activated, the previous valid setlist stays active and the reason names the asset
    And a deliberately bypassed asset plays at unity and is never reported as peak-verified

  @status:implemented @spec:A13 @adr:0022 @test:tests.test_normalization_import.RealAnalysis.test_measurements_are_reused_for_identical_content_under_any_name_and_any_policy @test:tests.test_normalization_import.RealAnalysis.test_a_policy_change_replans_the_active_setlist_from_stored_measurements_only @test:tests.test_measurements.Store.test_a_different_method_or_tool_version_makes_the_entry_stale @test:tests.test_measurements.CacheLifecycle.test_cleanup_removes_records_of_evicted_generations_but_keeps_retained_ones @test:tests.test_measurements.CacheLifecycle.test_a_pending_candidate_and_protected_generations_keep_their_records
  Scenario: Measurements belong to content, are reused, and a target change never re-decodes
    Given stored measurements for imported assets
    When the target changes or the same content is imported under another name
    Then the gains are derived again from the stored measurements without decoding
    And records of evicted generations are removed and protected or active ones never are

  @status:implemented @spec:A13 @spec:SP-22 @adr:0022 @test:tests.test_normalization_import.Concurrency.test_go_against_the_active_setlist_does_not_wait_for_a_staged_replacements_analysis @test:tests.test_normalization_import.Concurrency.test_analysis_is_preempted_when_playback_starts_and_resumes_only_when_idle @test:tests.test_normalization_import.Concurrency.test_removal_during_analysis_cancels_commits_nothing_and_keeps_the_active_setlist @test:tests.test_normalization_import.Concurrency.test_a_stale_plan_for_a_superseded_setlist_cannot_pin_gains_to_the_new_one @test:tests.test_normalization_import.Concurrency.test_a_plan_finished_during_playback_waits_for_idle_and_never_moves_a_running_gain @test:tests.test_normalization_import.RealProcess.test_a_running_decoder_is_killed_when_go_arrives_and_analysis_resumes_afterwards @test:tests.test_loudness.FakeTools.test_playback_priority_defers_a_running_measurement_and_leaves_no_process @test:tests.test_loudness.FakeTools.test_timeout_kills_the_whole_process_group_and_stores_nothing @test:tests.test_normalization_import.RealAnalysis.test_no_subprocess_or_record_write_runs_under_the_arbitration_lock
  Scenario: Analysis never interferes with playback and an interrupted measurement is never committed
    Given an import is analysing while the operator presses GO on the active setlist
    When playback starts
    Then GO is not delayed, the decoder process group is stopped and nothing partial is stored
    And analysis resumes only when the appliance is idle again and a superseded plan can never be activated

  @status:implemented @spec:A13 @adr:0022 @test:tests.test_normalization_playback.Gate.test_a_policy_change_never_alters_a_running_cue_and_applies_at_the_next_idle @test:tests.test_normalization_playback.Gate.test_a_measured_gain_is_pinned_to_the_session_and_passed_to_the_backend @test:tests.test_normalization_config.Managed.test_enabling_is_staged_confirmed_applied_and_changes_nothing_that_is_running @test:tests.test_normalization_config.Managed.test_policy_changes_are_refused_in_performance_where_cues_play @test:tests.test_normalization_config.Managed.test_the_bypass_list_and_unknown_normalization_keys_are_protected
  Scenario: A policy change never alters a playing cue and follows the staged idle-only configuration contract
    Given a cue is playing with its pinned gain
    When the policy is changed
    Then the running cue keeps its gain and the change is staged, confirmed and applied only while idle

  @status:implemented @spec:A13 @spec:SP-22 @adr:0022 @test:tests.test_normalization_controller.Inspect.test_per_asset_state_measurements_gain_and_policy_revision_are_reported @test:tests.test_normalization_controller.Inspect.test_every_activity_state_and_a_refused_candidate_are_visible @test:tests.test_normalization_controller.Inspect.test_inspection_changes_nothing_and_never_starts_audio @test:tests.test_normalization_controller.StatusV1Unchanged.test_enabling_the_policy_adds_nothing_to_the_published_status
  Scenario: Per-asset normalisation state is inspectable without changing the status contract
    Given an enabled policy with measured, unmeasurable and pending assets
    When a simulated controller inspects the normalisation state
    Then each asset shows its state, loudness, true peak, gain, validity and policy revision
    And the cue.status v1 document is identical with the policy on and off

  # PR 26 independent review (2026-12-26): F01 identity, F02 stream, F03 resolution, F04 lifecycle, F05 storage, F06 config.
  @status:implemented @spec:A13 @spec:SP-22 @adr:0022 @test:tests.test_normalization_review.F01ContentIdentity.test_same_size_replacement_cannot_authorise_go_with_the_old_measurement @test:tests.test_normalization_review.F01ContentIdentity.test_no_measurement_is_stored_under_the_stale_digest @test:tests.test_normalization_review.F01ContentIdentity.test_duplicate_usb_reinsertion_with_damaged_cached_content_is_refused @test:tests.test_normalization_review.F01ContentIdentity.test_a_damaged_previous_generation_is_re_imported_and_measured_as_what_it_now_is @test:tests.test_normalization_review.F01ContentIdentity.test_genuinely_identical_content_reuses_the_measurement_after_one_verification @test:tests.test_normalization_review.F01ContentIdentity.test_no_hashing_or_measurement_happens_under_the_lock_or_in_the_go_path
  Scenario: A stored measurement never authorises content other than the content it was made from
    Given a cached quiet file whose measurement is stored
    When the cached file is replaced by a louder file of exactly the same size and the appliance restarts
    Then the old measurement is not reused, nothing is stored under the old digest and GO is refused
    And genuinely identical content reuses its measurement after one verification outside the lock

  @status:implemented @spec:A13 @spec:SP-22 @adr:0022 @test:tests.test_normalization_review.F02StreamIdentity.test_two_audio_streams_are_unsupported_whatever_the_extension_says @test:tests.test_normalization_review.F02StreamIdentity.test_no_audio_stream_and_unsupported_channel_layouts_are_refused_explicitly @test:tests.test_normalization_review.F02StreamIdentity.test_a_single_stream_is_measured_whatever_its_container_or_extension @test:tests.test_normalization_review.F02ImportRefusal.test_a_multi_stream_file_cannot_be_activated_or_receive_a_verified_decision @test:tests.test_normalization_review.F02ImportRefusal.test_an_explicit_bypass_stays_a_deliberate_unverified_unity_choice @test:tests.test_normalization_review.F02RealMpv.test_single_stream_wav_and_flac_render_the_pinned_attenuation
  Scenario: A normalised asset has exactly one audio stream so the measured stream is the played stream
    Given a file with a quiet first and a loud default second audio stream under a misleading extension
    When it is imported with normalisation enabled
    Then it is refused with an explicit reason and never receives a verified gain
    And single-stream files keep playing and render the pinned attenuation

  @status:implemented @spec:A13 @spec:SP-22 @adr:0022 @test:tests.test_normalization_review.F03ConservativeCeiling.test_a_printed_value_on_the_ceiling_is_not_called_compliant @test:tests.test_normalization_review.F03ConservativeCeiling.test_just_above_just_below_and_exactly_on_the_rounding_boundary @test:tests.test_normalization_review.F03ConservativeCeiling.test_no_positive_gain_and_no_rounding_toward_amplification_over_the_ranges @test:tests.test_normalization_review.F03RealAudio.test_the_reviewers_minus_1_96_dbtp_fixture_is_now_attenuated_below_the_ceiling @test:tests.test_normalization_review.F03RealAudio.test_high_intersample_peaks_use_the_true_peak_not_the_sample_peak @test:tests.test_normalization_review.F03RealAudio.test_a_quiet_asset_with_one_loud_transient_is_limited_by_the_peak_not_the_loudness @test:tests.test_normalization_review.F03RenderedOutput.test_output_peak_meets_the_ceiling_after_the_conservative_gain
  Scenario: The ceiling decision accounts for the 0.1 dB measurement resolution
    Given a source whose printed true peak equals the ceiling although its real peak is above it
    When the gain is derived
    Then the printed true peak plus 0.10 dB is used and the rendered output stays at or below the ceiling
    And material safely below the ceiling keeps unity and no gain is ever positive

  @status:implemented @spec:A13 @adr:0022 @test:tests.test_normalization_review.F04Lifecycle.test_already_cancelled_work_starts_no_process_at_all @test:tests.test_normalization_review.F04Lifecycle.test_playback_already_active_defers_without_starting_heavy_work @test:tests.test_normalization_review.F04Lifecycle.test_cancellation_between_probing_and_decoding_never_decodes @test:tests.test_normalization_review.F04Lifecycle.test_cancellation_during_a_fast_successful_decode_does_not_return_valid @test:tests.test_normalization_review.F04Lifecycle.test_playback_starting_after_the_output_is_parsed_but_before_acceptance_defers @test:tests.test_normalization_review.F04Lifecycle.test_excessive_output_is_dropped_while_it_streams_not_buffered @test:tests.test_normalization_review.F04Lifecycle.test_a_raising_callback_still_kills_and_reaps_the_decoder @test:tests.test_normalization_review.F04Planner.test_a_result_that_completes_as_playback_starts_is_discarded_and_measured_again_when_idle
  Scenario: Cancellation and playback priority are honoured on fast paths and output buffering is bounded
    Given a measurement tool that finishes within one polling interval
    When the work was already cancelled, or playback is or becomes active, at any lifecycle boundary
    Then no result is accepted or stored and no process outlives the attempt
    And a tool that prints 80 MB of output never holds more than a bounded tail in memory

  @status:implemented @spec:A13 @adr:0022 @test:tests.test_normalization_review.F05Admission.test_free_space_exactly_at_the_reserve_persists_nothing_and_playback_stays_possible @test:tests.test_normalization_review.F05Admission.test_free_space_short_of_one_record_allocation_is_refused_and_enough_is_admitted @test:tests.test_normalization_review.F05Admission.test_a_maximum_cache_size_already_reached_refuses_the_write @test:tests.test_normalization_review.F05Admission.test_a_write_failure_keeps_the_valid_result_in_memory_and_cleans_up @test:tests.test_normalization_review.F05Admission.test_protected_and_active_generations_keep_their_records_through_import_and_eviction_cycles
  Scenario: Measurement metadata obeys the cache storage admission
    Given free space at the reserve or a cache at its maximum
    When a valid measurement would be persisted
    Then no record is written and nothing is evicted, the valid result is kept in bounded memory and playback is still possible

  @status:implemented @spec:A13 @adr:0022 @test:tests.test_normalization_review.F06Configuration.test_malformed_bypass_entries_fail_through_controlled_validation @test:tests.test_normalization_review.F06Configuration.test_non_finite_and_enormous_numbers_are_refused_without_an_exception @test:tests.test_normalization_review.F06Configuration.test_invalid_section_and_field_types_are_refused @test:tests.test_normalization_review.F06Configuration.test_valid_configurations_are_unchanged
  Scenario: Malformed normalisation configuration fails through controlled validation
    Given a normalization section with nested, null, boolean or oversized bypass entries or enormous numbers
    When the configuration is loaded
    Then a configuration error names the setting and no Python exception escapes

  # PR 26 second review (2026-12-26): F07 the identity verified for a preparation stays bound to the measurement.
  @status:implemented @spec:A13 @spec:SP-22 @adr:0022 @test:tests.test_normalization_review.F07BoundIdentity.test_loud_file_replaced_by_quiet_after_verification_then_restored_is_never_contaminated @test:tests.test_normalization_review.F07BoundIdentity.test_a_change_while_the_measurement_waits_for_playback_to_end @test:tests.test_normalization_review.F07BoundIdentity.test_a_change_during_analysis_is_detected_by_the_signature_of_the_verified_bytes @test:tests.test_normalization_review.F07BoundIdentity.test_a_stored_measurement_is_not_used_when_the_file_changes_after_verification @test:tests.test_normalization_review.F07BoundIdentity.test_a_stable_asset_is_hashed_and_decoded_once_and_a_policy_change_reanalyses_nothing @test:tests.test_normalization_review.F07BoundIdentity.test_records_from_the_defective_lifecycle_revision_are_stale_and_regenerated @test:tests.test_normalization_review.F07Handoff.test_a_staged_file_rewritten_while_it_is_being_verified_fails_the_import @test:tests.test_normalization_review.F07Handoff.test_a_retained_generation_changed_after_its_checksum_pass_is_not_vouched_for
  Scenario: A measurement is bound to the content verified for the same preparation, through every wait
    Given a loud file whose SHA-256 was verified for preparation
    When it is replaced by a quiet file of the same size before the measurement and then restored
    Then the quiet content is never measured under the loud digest, nothing is stored or remembered, and no verified gain is created
    And the restored original is verified again and receives its correct attenuation

  # PR 26 third review (2026-12-26): F08 bounded timestamp settling, independent of the wall clock, absent when disabled.
  @status:implemented @spec:A13 @adr:0022 @adr:0003 @test:tests.test_normalization_review.F08BoundedSettling.test_a_timestamp_a_day_or_years_in_the_future_never_waits_and_is_untrusted @test:tests.test_normalization_review.F08BoundedSettling.test_the_clock_stepping_backwards_while_settling_is_untrusted_and_still_bounded @test:tests.test_normalization_review.F08BoundedSettling.test_a_file_that_keeps_changing_while_settling_is_bounded_and_untrusted @test:tests.test_normalization_review.F08V1Isolation.test_a_wall_clock_far_behind_the_file_timestamps_cannot_stall_or_prevent_import @test:tests.test_normalization_review.F08V1Isolation.test_retained_generation_reuse_performs_no_normalization_timestamp_settling @test:tests.test_normalization_review.F08V1Isolation.test_content_integrity_checks_are_unchanged @test:tests.test_normalization_review.F08Enabled.test_an_untrusted_timestamp_is_backed_by_content_hashing_at_every_check @test:tests.test_normalization_review.F08Enabled.test_a_swap_after_verification_is_refused_even_when_timestamps_cannot_be_trusted @test:tests.test_normalization_review.F08Enabled.test_no_settling_hashing_or_signature_work_happens_under_the_lock_or_in_go
  Scenario: Timestamp settling is bounded and never depends on the system clock
    Given a system clock days or years away from the cached files' change times
    When USB content is imported or a retained generation is reused, with or without normalisation
    Then no wait exceeds the 50 ms settling bound and the legacy import is not delayed or prevented
    And with normalisation an untrusted timestamp is backed by content hashing and never verifies a swapped file

  @status:hardware @spec:A13 @adr:0022
  Scenario: Listening qualification of the exploratory loudness policy with the band and FOH
    Given the operator procedure in docs/LOUDNESS.md is followed on the OptiPlex and the rehearsal PA
    When representative material is played with the policy disabled and then enabled
    Then the operator records whether -18 LUFS and -2 dBTP, or other values, suit the band and FOH
    And only a dated acceptance record, never an automated test, satisfies this scenario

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

  @status:implemented @spec:A13 @adr:0022 @adr:0020 @test:tests.test_store_publication.PinnedGainTests.test_a_later_policy_cannot_change_an_existing_build_and_a_new_publication_may_differ @test:tests.test_store_publication.PinnedGainTests.test_the_playback_plan_reads_the_pinned_gain_without_analysis_or_configuration @test:tests.test_store_publication.PinnedGainTests.test_the_exact_gain_and_its_provenance_are_pinned_and_survive_restart
  Scenario: Normalisation policy changes never alter a playing or published cue
    Given a published build pinned to a policy revision
    When the policy changes and the appliance restarts
    Then the build keeps its pinned gains without reanalysis until a new build is published and activated while idle
    # The playback plan reads the pinned gain; applying it to a physical output is gated by V5 and audio qualification

  # ---- V4.2 ----

  @status:implemented @spec:A20 @adr:0017 @adr:0020 @test:tests.test_store_publication.SelectionTests.test_unsupported_playback_capability_is_reported_and_refused_never_approximated
  Scenario: A selected build with cue forms the playback engine cannot play is reported and refused, never approximated
    Given a published build with an operator-ended multi-layer cue and the existing single-layer playback engine
    When the build is activated and its playback plan is requested
    Then the selection is durably valid, playback support is reported unavailable because composite scheduling does not exist, and the plan is refused instead of flattened
    # Composite scheduling is the proposed ADR 0019 (V5); nothing here decides it

  # ---- Headroom, simultaneous buses and the reference input (ADR 0038, 0041, Accepted). Planned ---------------

  @status:planned @requires-hardware @spec:A109 @spec:A111 @adr:0019 @adr:0038
  Scenario: Bus A and Bus B play simultaneously and independently with an adaptive layer on Bus B
    Given a qualified four-output profile, an imported cue on Bus A and an adaptive layer on Bus B
    When both play
    Then Bus A is unaffected by adaptation, Bus B's adaptive layer follows the clock and a rhythmic reference input does not alter either bus

  @status:planned @spec:A116 @adr:0041 @adr:0022
  Scenario: Combined output headroom is validated including authored gain, normalisation and adaptation extremes
    Given layers with authored gains, pinned normalisation gains, a worst-case loop overlap, release tails and adaptive layers at their qualified extremes
    When the arrangement is validated
    Then per-channel and combined bus peaks are checked, a violation is a finding before approval and no gain is changed automatically

  @status:planned @spec:A116 @adr:0041 @adr:0022
  Scenario: Layer gain is not permission for unrestricted amplification
    Given a layer gain request that would amplify beyond the attenuation-only guarantee
    When it is submitted
    Then it is refused as out of bounds because layer gain is attenuation-only (owner decision O6) and no amplification policy exists

  # ---- Foundational V5 additions (simulated engine; ADR 0019 Accepted) -----------------------------------------

  @status:implemented @spec:A116 @spec:§7.1 @adr:0019 @adr:0041 @test:tests.test_schedule_plan.HeadroomTests.test_overlapping_layers_on_one_bus_add_at_their_peaks @test:tests.test_schedule_plan.HeadroomTests.test_authored_gain_restores_headroom_and_no_limiter_is_applied @test:tests.test_schedule_plan.HeadroomTests.test_an_unmeasured_peak_is_never_assumed_safe @test:tests.test_schedule_routing.RenderedEvidenceTests.test_35_the_combined_bus_peak_never_exceeds_the_validated_worst_case
  Scenario: Combined free-running layer peaks on each bus are validated against the headroom ceiling and no limiter is applied
    Given layers whose peaks overlap on one bus
    When the cue plan is validated
    Then a cue whose worst-case combined peak exceeds the ceiling or whose peak was not measured is refused and nothing is limited or normalised automatically
    # Adaptation extremes (the rest of A116) belong to V5T and stay planned above.

  @status:implemented @spec:A116 @spec:SP-22 @adr:0041 @adr:0022 @test:tests.test_schedule_routing.RenderedEvidenceTests.test_34_authored_and_pinned_gain_apply_exactly_once @test:tests.test_schedule_routing.RenderedEvidenceTests.test_33_left_and_right_stay_distinct_and_the_gain_is_exact @test:tests.test_schedule_plan.GainTests.test_authored_gain_is_attenuation_only @test:tests.test_schedule_plan.GainTests.test_the_pinned_normalisation_gain_cannot_amplify @test:tests.test_schedule_routing.RenderedEvidenceTests.test_gain_and_routing_are_identical_on_both_sides_of_a_loop_seam
  Scenario: Authored layer gain and the pinned normalisation gain are applied once, attenuate only and keep the stereo channels distinct
    Given a stereo layer with an authored gain and an asset with a pinned normalisation gain
    When the cue is rendered on the simulated engine, across loop seams
    Then the effective gain is their sum applied once, no amplification is accepted and left and right keep their own samples and channels
