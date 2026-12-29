# Cue V2 behavioural scenarios: logical cues with several layers and their termination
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

Feature: Composite cues, layers, silence and termination

  @status:planned @spec:A06 @adr:0017 @adr:0020
  Scenario: A published show survives removal of the USB stick and cache eviction
    Given a published show that uses imported audio
    When the stick is removed and the USB cache is evicted
    Then the show still plays all required audio

  @status:implemented @spec:A07 @adr:0019 @test:tests.test_schedule_scheduler.FiniteSchedulingTests.test_2_simultaneous_layers_share_one_timeline_and_3_independent_buses @test:tests.test_schedule_scheduler.FiniteSchedulingTests.test_the_bus_never_changes_the_timing @test:tests.test_schedule_routing.RenderedEvidenceTests.test_27_simultaneous_buses_are_independent_with_no_hidden_mixing
  Scenario: One GO starts every layer of a composite cue on the shared clock
    Given a cue with an imported sample on Bus A and a generated texture on Bus B
    When the operator presses GO
    Then one logical cue is started and each layer starts at its offset on one timeline

  @status:hardware @spec:A07 @adr:0029
  Scenario: Physical outputs carry the right buses without bleed and with the piano offset
    Given a qualified four-output interface and a composite cue
    When GO is pressed with the audio loopback attached
    Then Bus A appears only on its jacks and Bus B only on its jacks
    And the delayed layer starts at its authored offset

  @status:implemented @spec:A10 @spec:§6.4 @adr:0019 @test:tests.test_schedule_scheduler.FiniteSchedulingTests.test_1_single_layer_finite_cue @test:tests.test_schedule_scheduler.FiniteSchedulingTests.test_4_fixed_offset_starts_and_5_silence_between_layers @test:tests.test_schedule_scheduler.LoopTests.test_6_finite_loop_by_count_ends_exactly_after_the_last_cycle @test:tests.test_schedule_scheduler.LoopTests.test_finite_loop_by_duration_cuts_the_last_cycle_at_the_duration @test:tests.test_schedule_scheduler.LoopTests.test_7_indefinite_loop_keeps_the_cue_active_without_a_timeline @test:tests.test_schedule_scheduler.LoopTests.test_8_intro_loop_outro_boundaries @test:tests.test_schedule_scheduler.StopBehaviourTests.test_an_authored_outro_is_the_release_and_has_its_own_length @test:tests.test_schedule_scheduler.StopBehaviourTests.test_immediate_release_starts_at_the_stop_frame_and_supersedes_the_seam
  Scenario: Layers support one-shot, loop, intro-loop-outro and fixed-offset behaviour
    Given manually prepared fixtures for each layer type
    When the cue is played in the engine under test
    Then each layer starts, loops and releases per its manifest

  @status:hardware @spec:A10 @adr:0029
  Scenario: Repeated seam playback, stop mid-intro and stop near the seam are clean
    Given loop assets on the qualified interface
    When the cue loops for 60 minutes and STOP is pressed at varied moments
    Then there are no dropouts or audible discontinuities and release stays within its bound

  @status:implemented @spec:A08 @test:tests.test_schedule_scheduler.FiniteSchedulingTests.test_a_cue_without_layers_is_deliberate_silence_that_completes_at_once @test:tests.test_schedule_lifecycle.NaturalCompletionTests.test_11_natural_completion_arms_the_next_cue_and_never_starts_it @test:tests.test_schedule_lifecycle.NaturalCompletionTests.test_a_cue_with_a_pending_delayed_layer_is_still_active_in_the_silence_before_it
  Scenario: Deliberate silence and manual triggering are valid states
    Given a cue whose layers have finished or a song with gaps between cues
    When time passes without a GO
    Then the appliance stays silent and READY, with no automatic next cue

  @status:implemented @spec:A08 @spec:§6.2 @adr:0018 @test:tests.test_schedule_lifecycle.StopAndAdvancementTests.test_13_normal_stop_of_an_operator_ended_cue_releases_then_arms_the_next @test:tests.test_schedule_lifecycle.StopAndAdvancementTests.test_14_stop_during_the_intro_releases_at_the_intro_end @test:tests.test_schedule_lifecycle.StopAndAdvancementTests.test_15_stop_near_a_loop_seam @test:tests.test_schedule_lifecycle.StopAndAdvancementTests.test_17_stop_cancels_a_delayed_layer_before_it_begins @test:tests.test_schedule_scheduler.CancellationAndOrderTests.test_17_stop_cancels_every_delayed_start_permanently @test:tests.test_schedule_command_boundary.F07CommandBoundaryTests.test_generic_stop_during_indefinite_playback_releases_the_scheduler
  Scenario: STOP ends a sustained prepared cue normally and arms the next cue
    Given a prepared cue with an indefinite required layer and a finished sample
    When the operator presses STOP
    Then every pending start is cancelled and the loop ends with its bounded release
    And the next cue is armed without playing

  @status:implemented @spec:A08 @adr:0018 @test:tests.test_schedule_lifecycle.StopAndAdvancementTests.test_12_early_stop_of_a_finite_cue_rearms_the_same_cue @test:tests.test_schedule_command_boundary.F07CommandBoundaryTests.test_generic_stop_during_finite_playback_reaches_the_session
  Scenario: Early STOP of a finite prepared cue re-arms the same cue
    Given a finite prepared cue is playing
    When the operator presses STOP
    Then the same cue is armed

  @status:implemented @spec:A09 @spec:§6.1 @adr:0018 @test:tests.test_schedule_lifecycle.StopAndAdvancementTests.test_16_a_second_stop_during_release_aborts_locally_and_rearms_the_interrupted_cue @test:tests.test_schedule_lifecycle.StopAndAdvancementTests.test_the_abort_is_not_reported_before_it_is_acknowledged @test:tests.test_schedule_lifecycle.FailureTests.test_22_an_unconfirmed_abort_is_never_silence_readiness_or_completion @test:tests.test_schedule_command_boundary.F07CommandBoundaryTests.test_repeated_generic_stop_during_release_aborts_the_session @test:tests.test_schedule_command_boundary.F10StructuredFailureTests.test_failed_termination_is_unconfirmed_whatever_the_wording
  Scenario: A second STOP during STOPPING aborts locally and no orphan sound follows
    Given a cue is releasing after STOP
    When STOP is pressed again
    Then all in-appliance audio stops at once, delayed starts never occur and the interrupted cue is armed

  @status:implemented @spec:A09 @adr:0018 @test:tests.test_schedule_lifecycle.RepeatedAndStaleTests.test_18_go_while_playing_or_stopping_starts_nothing_and_queues_nothing @test:tests.test_schedule_lifecycle.RepeatedAndStaleTests.test_19_a_late_completion_from_an_older_instance_cannot_affect_a_newer_one @test:tests.test_schedule_command_boundary.F07CommandBoundaryTests.test_generic_go_during_active_playback_is_ignored @test:tests.test_schedule_command_boundary.F07CommandBoundaryTests.test_unsupported_commands_mutate_nothing
  Scenario: GO is ignored while a cue is PLAYING or STOPPING
    Given a composite cue is playing or releasing
    When GO is pressed
    Then nothing starts and nothing is queued

  @status:implemented @spec:A08 @spec:A09 @spec:§6.2 @adr:0018 @test:tests.test_prepared_cues.NaturalCompletionTests.test_a_finite_prepared_cue_completes_and_arms_the_next_without_playing @test:tests.test_prepared_cues.StopSemanticsTests.test_early_stop_of_a_finite_prepared_cue_rearms_it @test:tests.test_prepared_cues.StopSemanticsTests.test_stop_of_an_operator_ended_cue_requests_the_release_and_advances_only_after_it @test:tests.test_prepared_cues.StopSemanticsTests.test_a_second_stop_during_stopping_requests_a_hard_abort_without_claiming_termination @test:tests.test_prepared_cues.StopSemanticsTests.test_go_and_navigation_are_refused_until_the_abort_is_acknowledged @test:tests.test_prepared_cues.StopSemanticsTests.test_the_acknowledgement_rearms_the_interrupted_cue_and_only_then_may_go_start @test:tests.test_prepared_cues.StopSemanticsTests.test_a_failed_abort_is_an_explicit_error_never_ready_and_never_an_advance @test:tests.test_prepared_abort_lifecycle.UnconfirmedTerminationLoadTests.test_load_is_refused_after_a_failed_abort_and_changes_nothing @test:tests.test_prepared_abort_lifecycle.UnconfirmedTerminationLoadTests.test_recovery_after_confirmation_then_ordinary_load_and_a_fresh_instance @test:tests.test_prepared_cues.FailureTests.test_a_failed_release_fails_safe_to_silence_without_advancing @test:tests.test_prepared_cues.OrderingTests.test_repeated_go_starts_one_cue @test:tests.test_prepared_cues.OrderingTests.test_a_completion_from_an_older_instance_never_affects_a_newer_cue @test:tests.test_prepared_cues.LegacyEquivalenceTests.test_legacy_kind_is_identical_to_the_deployed_engine_for_every_sequence
  Scenario: Foundation: simulated prepared-cue termination, advancement and racing events follow ADR 0018 and leave legacy cues unchanged
    Given a deterministic simulated state model driven by commands and playback events, with finite, operator-ended and legacy cues
    When GO, STOP, navigation and delayed, duplicate, stale, failed and racing events are applied
    Then finite completion arms the next cue silently, early STOP re-arms, operator-ended STOP releases then arms the next, a second STOP requests a hard abort and the interrupted cue is re-armed only when the abort is acknowledged (GO, navigation and replacing the sequence are refused meanwhile, also after a failed abort until termination is confirmed), failures never advance, stale events are ignored and legacy cues behave exactly as the deployed engine
    # The state contract itself (ADR 0018). Since foundational V5 (ADR 0019, Accepted 2026-12-29) the same contract drives the SIMULATED scheduler: the composite scenarios above are implemented against the simulated engine only. No physical output, backend, interface qualification or hour-long listening evidence exists (the @status:hardware scenarios stay open).

  @status:implemented @spec:A08 @spec:§6.4 @adr:0019 @test:tests.test_schedule_lifecycle.FailureTests.test_20_a_required_layer_failing_to_start_fails_the_whole_cue @test:tests.test_schedule_lifecycle.FailureTests.test_a_failure_at_the_first_frame_leaves_no_sound_at_all @test:tests.test_schedule_lifecycle.FailureTests.test_21_a_failed_release_fails_safe_without_advancing @test:tests.test_schedule_plan.RequiredLayerTests.test_optional_layers_and_degradation_are_not_available
  Scenario: A failed required layer aborts the whole cue visibly
    Given a composite cue
    When a required layer fails to start
    Then every layer is stopped, the error is shown, nothing advances and no automatic restart occurs

  @status:implemented @spec:A07 @spec:A10 @spec:§6.4 @adr:0019 @test:tests.test_schedule_scheduler.BoundedWorkTests.test_long_loops_land_on_their_exact_frames_without_accumulating_drift @test:tests.test_schedule_scheduler.BoundedWorkTests.test_38_ten_hours_of_looping_keep_one_live_event_per_layer @test:tests.test_schedule_scheduler.ReplayAndBlockTests.test_40_the_trace_is_independent_of_the_frame_block_size @test:tests.test_schedule_scheduler.ReplayAndBlockTests.test_9_no_boundary_event_is_lost_or_duplicated_at_a_block_edge @test:tests.test_schedule_scheduler.ReplayAndBlockTests.test_10_identical_inputs_and_command_traces_give_identical_events
  Scenario: Layer offsets and loops are scheduled on one sample-frame timeline
    Given a simulated engine, immutable fixtures, a long loop and a delayed layer
    When the cue is run for a long simulated duration
    Then every start, loop restart and release lands on its exact frame with no accumulating drift

  @status:hardware @spec:A10 @spec:A07 @adr:0029
  Scenario: Layer alignment does not drift on the real interface clock
    Given the qualified four-output interface and a long loop with a delayed layer
    When the cue runs for 60 minutes with loopback measurement
    Then simultaneous stems stay within the qualified alignment bound

  @status:implemented @spec:A07 @spec:§5.2 @adr:0019 @test:tests.test_schedule_preview.PreviewIsolationTests.test_37_preview_alters_no_published_material_setlist_build_or_library @test:tests.test_schedule_preview.PreviewIsolationTests.test_preview_writes_nothing_to_disk @test:tests.test_schedule_isolation.SchedulingIsolationTests.test_no_runtime_module_imports_the_scheduling_package @test:tests.test_schedule_isolation.SchedulingIsolationTests.test_composite_scheduling_is_still_not_a_playback_capability
  Scenario: Simulated composite playback never activates a persistent show
    Given a composite cue built from immutable test fixtures
    When it is played on the simulated engine
    Then no prepared show is persisted or selected and the USB-only profile is unaffected

  # ---- Timing-sensitive layers in composite cues (ADR 0038, 0041, Accepted). Planned, none implemented ----------
  # I33 (docs/INVESTIGATIONS-I33.md) showed on synthetic traces that the V5 scheduler can host these; that is investigation evidence, not an implementation, and promotes nothing. The production scheduler refuses every non-free-running layer.

  @status:planned @spec:A111 @spec:A108 @adr:0041 @adr:0019
  Scenario: Free-running and adaptive layers play together on one sample timeline
    Given a composite cue with free-running layers and a pulse-following layer on one shared musical clock
    When the cue plays against a simulated timing trace that speeds up
    Then free-running layers keep their authored sample-frame timing exactly and only the adaptive layer follows the clock within its bound

  @status:planned @spec:A108 @adr:0041 @adr:0019
  Scenario: Coupled timing-sensitive layers stay aligned to each other
    Given two beat-synchronised layers authored as coupled
    When the clock adapts
    Then their relative offset is preserved and they move together

  @status:planned @spec:A108 @adr:0019 @adr:0038
  Scenario: Time-relative and musically relative scheduling coexist deterministically
    Given a cue with a layer at a fixed offset in time and a layer at a beat-relative anchor
    When the same simulated timing trace is replayed twice
    Then both layers start at the same sample frames in both runs

  @status:planned @spec:A112 @adr:0041 @adr:0018
  Scenario: STOP and release semantics are preserved while layers adapt
    Given a playing composite cue with an adaptive layer
    When STOP is pressed
    Then pending starts are cancelled, every layer follows its authored release within the bound and the adaptive layer does not extend it

  # ---- Foundational V5 additions (simulated engine; ADR 0019 Accepted) -----------------------------------------

  @status:implemented @spec:§8.11.9 @adr:0019 @adr:0018 @test:tests.test_schedule_preview.PreviewIsolationTests.test_36_selecting_and_previewing_never_changes_the_performance_selection @test:tests.test_schedule_preview.PreviewIsolationTests.test_preview_uses_the_production_scheduler_not_a_second_one @test:tests.test_schedule_preview.PreviewIsolationTests.test_preview_and_performance_produce_identical_scheduling_for_the_same_arrangement @test:tests.test_schedule_preview.PreviewIsolationTests.test_preview_never_relaxes_the_routing_rejection
  Scenario: A simulated preview of an authored arrangement uses the performance scheduler and touches no performance state
    Given an immutable draft-like arrangement and a performance selection with an armed cue
    When the arrangement is previewed on the simulated engine
    Then it plays only after an explicit play, with the same scheduling as a performance, and never alters the armed cue, the setlist, the build, published assets or the routing rejection
    # Integration checkpoint IC1 is NOT complete: V7 creative arrangements, takes and sessions do not exist.

  @status:implemented @spec:A10 @spec:§6.4 @adr:0019 @test:tests.test_schedule_scheduler.ReplayAndBlockTests.test_40b_abort_and_failure_traces_are_block_size_independent @test:tests.test_schedule_scheduler.CancellationAndOrderTests.test_a_stop_on_the_frame_a_start_is_due_cancels_that_start @test:tests.test_schedule_scheduler.CancellationAndOrderTests.test_a_layer_ending_on_the_stop_frame_ended_naturally_first @test:tests.test_schedule_scheduler.CancellationAndOrderTests.test_an_end_precedes_a_start_on_the_same_frame_in_plan_order @test:tests.test_schedule_scheduler.CancellationAndOrderTests.test_41_invalid_or_overflowing_frame_values_are_refused @test:tests.test_schedule_scheduler.BoundedWorkTests.test_39_repeated_start_stop_cycles_retain_nothing
  Scenario: Events on one frame have one documented order and the scheduler is bounded and deterministic
    Given composite cues with simultaneous ends, starts, seams, STOP, abort and failure on the same frames
    When the same command trace is replayed with different frame block sizes and repeated many times
    Then the event traces are identical, invalid frames are refused and no queue or instance state accumulates
