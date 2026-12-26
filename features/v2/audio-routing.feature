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

  # V3 (2026-12-26): ADR 0022 Accepted by the owner; implemented against generated fixtures and the real ffmpeg and mpv
  # (traceability: ADR 0022, ADR 0003, A13, SP-22, investigation I11 loudness part, docs/INVESTIGATIONS-I11.md; technology ADR 0035 is Proposed and is deliberately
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

  @status:planned @spec:A13 @adr:0022 @adr:0020
  Scenario: Normalisation policy changes never alter a playing or published cue
    Given a published build pinned to a policy revision
    When the policy changes
    Then the active build keeps its pinned gains until a new build is published and activated while idle
