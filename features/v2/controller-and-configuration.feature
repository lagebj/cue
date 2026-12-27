# Cue V2 behavioural scenarios: typed controller protocol, link loss and staged YAML configuration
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

Feature: Dedicated controller lifecycle and validated configuration

  @status:implemented @requires-hardware @spec:A26 @adr:0023 @test:tests.test_controller_sessions.ReconnectionTests.test_8_controller_restart_while_the_appliance_is_playing @test:tests.test_controller_sessions.ReconnectionTests.test_9_controller_reconnect_while_a_cue_is_stopping @test:tests.test_controller_foreground.PhysicalIndependenceTests.test_unplugging_the_controller_during_playback_changes_nothing @test:tests.test_controller_freshness.LinkTests.test_a_lost_connection_is_link_lost_not_the_last_state @test:tests.test_controller_freshness.LinkTests.test_stale_state_is_never_presented_as_ready_or_playing
  Scenario: Phone disconnection never changes playback
    Given a cue is playing and a controller (simulated, or the real phone) is connected
    When the controller link disconnects or stalls
    Then playback and pedal STOP continue and status is UNKNOWN until a fresh snapshot arrives

  @status:implemented @requires-hardware @spec:A26 @adr:0023 @test:tests.test_controller_messages.EnvelopeTests.test_every_malformed_shape_is_a_rejection_with_a_stable_code_never_an_exception @test:tests.test_controller_messages.BoundsTests.test_collection_string_depth_and_node_bounds @test:tests.test_controller_sessions.ReplayAndOrderingTests.test_a_duplicate_request_is_answered_without_a_second_execution @test:tests.test_controller_sessions.ReplayAndOrderingTests.test_reordered_requests_cannot_repeat_or_apply_late @test:tests.test_controller_sessions.ReplayAndOrderingTests.test_a_request_from_an_earlier_control_epoch_is_rejected_after_a_mode_change
  Scenario: Stale, duplicated, reordered and malformed controller messages are rejected
    Given a controller session
    When messages are replayed, reordered, oversized or malformed
    Then they are rejected with stable codes and no command executes

  @status:implemented @requires-hardware @spec:A26 @adr:0023 @test:tests.test_controller_sessions.ReconnectionTests.test_4_replay_from_a_previous_session_is_rejected @test:tests.test_controller_sessions.ReconnectionTests.test_1_disconnect_before_request_delivery @test:tests.test_controller_sessions.ReconnectionTests.test_no_controller_lifecycle_event_starts_playback_and_no_go_is_ever_retried @test:tests.test_controller_sessions.SessionLifecycleTests.test_connecting_executes_nothing_and_grants_a_fresh_authoritative_snapshot
  Scenario: Reconnect creates a new session and no queued command runs
    Given commands queued before a disconnect
    When the phone reconnects
    Then old commands are invalid, authoritative state is read fresh and no GO is retried

  @status:implemented @spec:A26 @spec:§10.3 @test:tests.test_presentation.FreshnessTests.test_stale_state_never_presents_ready_or_playing @test:tests.test_presentation.FreshnessTests.test_replayed_or_reordered_messages_do_not_refresh @test:tests.test_presentation.AcceptedStateOrderingTests.test_reordered_older_message_never_replaces_the_newest_accepted_state @test:tests.test_presentation.FreshnessHistoryTests.test_replay_of_a_stale_snapshot_after_garbage_does_not_revive_it @test:tests.test_presentation.DecodeTests.test_invalid_payloads @test:tests.test_presentation.DecodeTests.test_unsupported_schema_version_is_incompatible_not_invalid @test:tests.test_presentation.FreshnessTests.test_incompatible_version
  Scenario: The v1 read-only status contract is compatible and fails safe
    Given a consumer of the v1 status file
    When the file is stale, replayed or reordered, malformed or of an unsupported schema version
    Then stale status is never live or ready, replayed or reordered messages do not refresh it, malformed payloads are invalid and unsupported versions are incompatible

  @status:hardware @spec:A27 @adr:0026
  Scenario: The dedicated ZenPad survives startup, reconnect and sustained charging at 2 m and 10 m
    Given the qualified management device (ZenPad P01Z) and cable
    When the rehearsal-length workload runs and the phone is reconnected
    Then power and data hold and recovery from depletion is documented

  @status:implemented @spec:A24 @adr:0023 @test:tests.test_controller_config.ProtocolConfigTests.test_the_full_staged_confirmed_applied_and_rolled_back_flow @test:tests.test_controller_config.ServiceTests.test_the_applied_change_survives_a_restart_and_staged_state_does_not @test:tests.test_controller_config.ServiceTests.test_a_second_proposal_cannot_overwrite_the_first @test:tests.test_controller_config.ServiceTests.test_rollback_restores_the_previous_valid_configuration_and_is_itself_reversible @test:tests.test_controller_config.FailureTests.test_a_failed_final_replacement_leaves_the_configuration_and_the_older_previous_intact
  Scenario: Settings are staged, validated, applied atomically and reversible
    Given the appliance is idle in MANAGEMENT
    When a valid change is staged and applied, then another invalid or conflicting change is attempted
    Then the valid change survives a restart and can be rolled back, and the invalid one is rejected

  @status:implemented @spec:A24 @adr:0023 @test:tests.test_controller_config.ProtocolConfigTests.test_configuration_mutation_is_admitted_only_in_management_while_idle @test:tests.test_controller_config.ProtocolConfigTests.test_staged_configuration_never_affects_the_running_appliance @test:tests.test_controller_config.ServiceTests.test_invalid_or_unmanageable_proposals_are_refused_and_alter_nothing @test:tests.test_controller_config.ServiceTests.test_rollback_cannot_change_protected_settings
  Scenario: Settings cannot change a playing cue or disable safeguards
    Given a cue is playing
    When a settings change is requested
    Then it is rejected, and no setting can disable the free-space reserve, command validation or safe boot

  @status:planned @spec:A29 @adr:0023
  Scenario: Diagnostics, exports and logs contain no unapproved paths or secrets
    Given a malformed USB, backup or message
    When it is rejected and reported
    Then the published text contains no absolute path, serial or credential

  @status:hardware @spec:A31
  Scenario: Offline concert dry run with the phone disconnected
    Given the full rig with no network, keyboard or monitor
    When repeated GO and STOP are performed with external FX on Bus B and the phone unplugged
    Then the show plays normally and the appliance shuts down cleanly

  @status:planned @spec:A83 @spec:§10.4 @adr:0023
  Scenario: Creative operations are admitted only in CREATIVE and refused elsewhere with stable reasons
    Given the operation admission matrix
    When selecting a source, editing layers, locking, changing musical context, generating or auditioning is requested in PERFORMANCE or MANAGEMENT
    Then each request is refused with a stable reason code and nothing changes
    And the same request in CREATIVE is validated and admitted

  @status:proposed @spec:A83 @spec:§10.4 @adr:0023 @decision:0033
  Scenario: Provisioning, removal and replacement of instruments and synthesis assets need MANAGEMENT while idle
    Given an installed instrument and an installed synthesis engine
    When provisioning, removal or replacement is requested in CREATIVE, in PERFORMANCE or while a cue is active
    Then it is refused with a stable reason code and the installed assets are unchanged
    And in MANAGEMENT while idle the consequences are shown before the operator confirms

  @status:planned @spec:A83 @spec:§10.4 @adr:0023
  Scenario: Read-only inspection authorises no mutation
    Given a controller session that may inspect the catalogue, the layers, the context and storage
    When it sends a mutating command that the matrix does not admit in the current mode
    Then the command is refused and the earlier inspection granted no right to mutate

  @status:planned @spec:A83 @spec:§10.4 @adr:0023
  Scenario: No controller or transport offers a path around appliance-side validation
    Given the terminal, the keyboard adapter and the simulated management device
    When the same command with an invalid identity, a stale revision or an unsupported capability is sent through each
    Then each is refused identically by the appliance with the same stable reason code
    And a control hidden or disabled on the device is never the enforcement

  @status:planned @spec:A83 @spec:§10.4 @adr:0023
  Scenario: Default deny does not exclude operations authorised elsewhere
    Given the operation admission matrix and the existing authorised operations GO, STOP, navigation, import, export, restore, settings and diagnostics
    When one of those operations is requested in a mode where its own contract admits it
    Then it is admitted under its own admission rules and the matrix neither refuses nor re-admits it

  # Foundation scenarios of milestone V2 (ADR 0023 Accepted 2026-12-26). SIMULATED controllers and fake capabilities only:
  # they prove the logical contract, not a transport, the ZenPad, or any creative capability (docs/CONTROLLER-PROTOCOL.md).

  @status:implemented @spec:A83 @spec:§10.4 @adr:0016 @adr:0023 @test:tests.test_controller_admission.MatrixRepresentationTests.test_every_matrix_row_is_represented_and_every_represented_row_is_in_the_matrix @test:tests.test_controller_admission.MatrixRepresentationTests.test_modes_idle_playback_and_refusal_codes_equal_the_matrix @test:tests.test_controller_admission.AdmissionFunctionTests.test_every_operation_in_every_mode_follows_its_row @test:tests.test_controller_admission.EnforcementTests.test_advertised_availability_equals_enforcement_in_every_mode @test:tests.test_controller_admission.EnforcementTests.test_a_refused_operation_changes_nothing @test:tests.test_controller_admission.UnavailableCapabilityTests.test_an_unimplemented_capability_is_never_promoted_by_a_fake
  Scenario: The admission matrix is one machine-readable table enforced by the appliance against fake capabilities
    Given the operation admission matrix of the specification and the deployed appliance with no creative capability
    When every semantic operation is requested in every mode, idle and active
    Then each is admitted or refused exactly as its row says with a stable reason code, an admitted operation without a capability is reported unavailable, and a refusal changes nothing

  @status:implemented @spec:A83 @spec:§10.4 @adr:0016 @adr:0023 @test:tests.test_controller_admission.EnforcementTests.test_creative_operations_are_refused_in_performance_and_management_and_admitted_in_creative @test:tests.test_controller_admission.EnforcementTests.test_provisioning_removal_and_replacement_need_management_while_idle @test:tests.test_controller_admission.ReadOnlyInspectionTests.test_inspection_grants_no_right_to_mutate @test:tests.test_controller_admission.EquivalentValidationTests.test_the_same_semantic_request_gets_the_same_answer_through_every_simulated_adapter @test:tests.test_controller_admission.EquivalentValidationTests.test_a_control_hidden_on_the_device_is_never_the_enforcement @test:tests.test_controller_admission.DefaultDenyScopeTests.test_operations_authorised_elsewhere_are_not_in_the_matrix_and_keep_their_own_admission
  Scenario: Simulated admission is identical through every adapter and inspection authorises nothing
    Given CREATIVE and MANAGEMENT enabled only in an isolated simulation with fake capabilities
    When the same semantic request is sent through different simulated adapters, or after an inspection
    Then the appliance gives the same answer each time and a control hidden on the device is never the enforcement

  @status:implemented @spec:A26 @adr:0016 @adr:0023 @test:tests.test_controller_admission.ModeOperationTests.test_the_deployed_configuration_refuses_every_mode_change_after_confirmation @test:tests.test_controller_admission.ModeOperationTests.test_a_mode_change_is_explicit_confirmed_idle_only_epoch_changing_and_silent @test:tests.test_controller_admission.ModeOperationTests.test_a_visible_error_is_not_confirmed_safe_idleness @test:tests.test_controller_admission.NavigationTests.test_navigation_through_the_protocol_never_starts_playback_and_is_ignored_while_playing @test:tests.test_controller_foreground.PhysicalIndependenceTests.test_a_subscribed_controller_core_changes_no_application_behaviour_for_any_short_command_sequence @test:tests.test_controller_foreground.PhysicalIndependenceTests.test_go_and_stop_work_with_no_controller_session_no_snapshot_and_no_core @test:tests.test_controller_isolation.IsolationTests.test_no_runtime_module_imports_the_controller_package @test:tests.test_controller_isolation.IsolationTests.test_the_two_additions_to_the_application_boundary_leave_the_deployed_defaults_unchanged
  Scenario: The controller never changes the deployed appliance or the physical path
    Given the deployed appliance in PERFORMANCE and a simulated controller core subscribed to it
    When any short sequence of physical and protocol commands is applied, or the controller is absent
    Then the application behaves identically, GO and STOP need no controller, and no runtime module imports the protocol

  @status:implemented @spec:A26 @spec:§10.3 @adr:0023 @test:tests.test_controller_freshness.LinkTests.test_a_replayed_or_reordered_snapshot_cannot_refresh_a_stale_link @test:tests.test_controller_freshness.LinkTests.test_a_new_application_instance_or_session_is_recognised_even_with_a_lower_sequence @test:tests.test_controller_freshness.BackpressureTests.test_a_stalled_consumer_never_blocks_the_physical_path_or_the_application_lock @test:tests.test_controller_freshness.BackpressureTests.test_a_conflating_consumer_never_accumulates_a_backlog @test:tests.test_controller_freshness.SnapshotContentTests.test_the_v1_status_contract_is_unchanged_and_does_not_accept_controller_messages
  Scenario: Controller snapshots are bounded, conflated, ordered and never revive stale state
    Given a simulated stalled or broken consumer of controller snapshots
    When the appliance publishes state changes and heartbeats
    Then delivery is bounded and conflating, a stalled consumer never blocks the application, and the v1 status contract is unchanged

  @status:implemented @spec:A29 @adr:0023 @test:tests.test_controller_messages.DiagnosticHygieneTests.test_paths_serials_and_credentials_are_removed @test:tests.test_controller_messages.DiagnosticHygieneTests.test_oversized_and_malformed_requests_leak_nothing_in_any_answer @test:tests.test_controller_config.ProtocolConfigTests.test_no_diagnostic_of_a_configuration_failure_contains_a_path
  Scenario: Rejected controller messages and configuration failures publish no path, serial or credential
    Given a malformed or oversized controller message, or a configuration that cannot be applied
    When it is rejected and reported
    Then the published text contains no absolute path, serial or credential

  @status:implemented @spec:A91 @spec:A93 @spec:A99 @spec:A102 @spec:A103 @adr:0016 @adr:0023 @test:tests.test_controller_foreground.ForegroundStopTests.test_stop_finishes_the_foreground_capture_and_leaves_background_and_pending_work_alone @test:tests.test_controller_foreground.ForegroundStopTests.test_cancellation_targets_are_distinct_explicit_semantic_commands @test:tests.test_controller_foreground.ControllerLossTests.test_a_stalled_or_failed_display_never_starts_a_capture_or_advances_a_slot @test:tests.test_controller_foreground.AuditionTests.test_an_invalid_or_unqualified_route_is_refused_before_any_audio @test:tests.test_controller_foreground.AuditionTests.test_audition_is_refused_with_playback_active_before_anything_else
  Scenario: Foreground STOP, explicit job cancellation and audition admission hold against fake capabilities
    Given a simulated capture, pending generation jobs and an audition route in an isolated CREATIVE simulation
    When STOP, a cancellation command, a link loss or an audition request arrives
    Then STOP finalises only the foreground operation, jobs are cancelled only by explicit semantic commands, and a link loss or an unsafe route starts no audio

  # Remediation of the independent review of PR 25 (F01 to F07): still simulation only, still no hardware evidence.

  @status:implemented @spec:A26 @spec:§10.3 @adr:0016 @adr:0023 @test:tests.test_controller_remediation.SessionAdmissionTests.test_a_request_whose_session_disconnected_before_admission_never_executes @test:tests.test_controller_remediation.SessionAdmissionTests.test_a_superseded_request_is_refused_and_effects_never_run_in_reverse_order @test:tests.test_controller_remediation.SessionAdmissionTests.test_a_stale_control_epoch_after_reservation_is_refused @test:tests.test_controller_remediation.SessionAdmissionTests.test_a_replay_after_history_eviction_is_still_refused_by_its_sequence @test:tests.test_controller_remediation.AdmittedOperationTests.test_an_operation_admitted_before_the_disconnect_keeps_its_own_lifecycle @test:tests.test_controller_remediation.SessionAdmissionTests.test_physical_go_and_stop_need_no_session_at_all
  Scenario: A reserved request is not an admitted one: a disconnect, a superseding request or a mode change before admission stops it
    Given a controller request whose identity and sequence number are reserved but which has not reached the admission point
    When its session disconnects, a later request is admitted first, or the control epoch changes
    Then the request is refused, nothing executes late or in reverse order, and an operation admitted before a disconnect keeps its own lifecycle

  @status:implemented @spec:A24 @adr:0016 @adr:0023 @test:tests.test_controller_remediation.ConfigurationTransactionTests.test_a_mode_change_during_preparation_means_the_apply_is_refused_and_nothing_is_written @test:tests.test_controller_remediation.ConfigurationTransactionTests.test_a_mode_change_during_an_admitted_transaction_is_refused_and_the_apply_completes @test:tests.test_controller_remediation.ConfigurationTransactionTests.test_a_confirmed_rollback_cannot_cross_into_performance @test:tests.test_controller_remediation.ConfigurationTransactionTests.test_physical_commands_never_wait_for_configuration_disk_io @test:tests.test_controller_remediation.ConfigurationTransactionTests.test_another_session_cannot_discard_or_apply_the_proposal @test:tests.test_controller_remediation.ConfigurationTransactionTests.test_a_delayed_status_read_with_an_obsolete_epoch_cannot_clear_a_newer_proposal @test:tests.test_controller_remediation.ExecutionBoundaryTests.test_configuration_io_never_runs_under_the_arbitration_lock
  Scenario: A configuration change is an admitted transaction that no mode transition can cross
    Given a confirmed apply or rollback in a simulated MANAGEMENT mode with a controlled blocking filesystem
    When a mode change is attempted during preparation or during the admitted transaction, or another session or a delayed read interferes
    Then the change is refused before admission or the mode change is refused until the transaction ends, a proposal stays with its session and epoch, and no configuration I/O runs under the arbitration lock

  @status:implemented @spec:A24 @adr:0023 @test:tests.test_controller_remediation.ConfigurationIntegrityTests.test_a_directory_sync_failure_after_the_live_replacement_restores_and_reports_truthfully @test:tests.test_controller_remediation.ConfigurationIntegrityTests.test_a_failed_restoration_is_reported_as_recovery_required_and_blocks_further_mutation @test:tests.test_controller_remediation.ConfigurationIntegrityTests.test_a_failure_before_any_replacement_leaves_everything_verified_intact @test:tests.test_controller_remediation.ConfigurationIntegrityTests.test_rollback_applies_exactly_the_previous_configuration_that_was_confirmed @test:tests.test_controller_remediation.ConfigurationRollbackRaceTests.test_a_previous_configuration_substituted_between_confirmation_and_execution_is_refused @test:tests.test_controller_remediation.ConfigurationIntegrityTests.test_repeated_changes_keep_one_bounded_rollback_copy_and_no_temporaries
  Scenario: A failed configuration transaction reports only what was verified and the rollback target is the one that was confirmed
    Given a simulated filesystem fault at any transaction boundary, or a rollback copy replaced after confirmation
    When the change or the rollback is attempted
    Then the outcome is reported as restored and verified, or as recovery required with further changes refused, and a substituted rollback target is never applied

  @status:implemented @spec:A26 @adr:0023 @test:tests.test_controller_remediation.SnapshotStreamTests.test_a_snapshot_from_a_disconnected_session_cannot_become_authoritative_again @test:tests.test_controller_remediation.SnapshotStreamTests.test_snapshots_after_connection_loss_are_ignored_until_a_new_session_is_established @test:tests.test_controller_remediation.SnapshotStreamTests.test_a_malformed_snapshot_never_raises_replaces_state_or_refreshes_freshness @test:tests.test_controller_remediation.SnapshotStreamTests.test_the_receiver_owns_what_it_accepted @test:tests.test_controller_remediation.SnapshotStreamTests.test_a_snapshot_is_one_coherent_view_of_a_single_mode_and_revision @test:tests.test_controller_remediation.SnapshotStreamTests.test_a_genuine_new_session_starts_with_a_fresh_low_sequence
  Scenario: Only the stream established by the connection is authoritative and every accepted snapshot is validated, owned and coherent
    Given a receiver that kept a snapshot of an earlier session, a lost connection, an older instance or a malformed message
    When those snapshots are replayed or a new connection is established
    Then the old stream is ignored, a malformed snapshot never raises or refreshes, accepted snapshots cannot be mutated by callers, and a snapshot never mixes two modes or revisions

  @status:implemented @spec:A83 @spec:§10.3 @adr:0016 @adr:0023 @test:tests.test_controller_remediation.RevisionTests.test_the_snapshot_exposes_the_domain_revision_and_a_domain_response_carries_it @test:tests.test_controller_remediation.RevisionTests.test_without_a_domain_capability_the_revision_is_explicitly_absent @test:tests.test_controller_remediation.RevisionTests.test_publication_needs_a_fresh_revision_and_an_explicit_confirmation @test:tests.test_controller_remediation.RevisionTests.test_a_confirmation_is_single_use_even_when_the_revision_did_not_advance @test:tests.test_controller_remediation.RevisionTests.test_a_confirmation_does_not_survive_an_intervening_revision_or_another_payload @test:tests.test_controller_remediation.RevisionTests.test_capture_needs_a_really_armed_target @test:tests.test_controller_remediation.RevisionTests.test_generation_is_refused_while_a_capture_is_active_in_a_batch_session @test:tests.test_controller_remediation.IdentifierListTests.test_every_malformed_identifier_list_is_a_validation_refusal_not_an_internal_error
  Scenario: Consequential operations need a fresh revision and a single-use confirmation, and simulated state decides capture admission
    Given a simulated provider with a domain revision, an armed or unarmed slot and a batch session
    When publication, deletion, capture, generation and malformed identifier lists are requested
    Then publication needs a fresh revision and a confirmation that cannot be reused, an unarmed slot cannot capture, generation waits for a batch capture, and malformed input is a validation refusal

  @status:implemented @spec:A26 @adr:0016 @adr:0023 @test:tests.test_controller_remediation.StalledProviderTests.test_physical_go_proceeds_while_a_read_only_inspection_is_stalled @test:tests.test_controller_remediation.StalledProviderTests.test_physical_stop_proceeds_while_a_read_only_inspection_is_stalled @test:tests.test_controller_remediation.StalledProviderTests.test_a_provider_result_arriving_after_the_epoch_changed_is_never_committed @test:tests.test_controller_remediation.ExecutionBoundaryTests.test_a_slow_quiescence_does_not_hold_the_lock_and_cannot_produce_a_false_performance @test:tests.test_controller_remediation.ExecutionBoundaryTests.test_slow_provider_calls_never_run_under_the_arbitration_lock_and_commits_always_do @test:tests.test_controller_remediation.PumpIndependenceTests.test_a_stalled_sink_never_blocks_the_physical_path_and_another_sink_is_served_by_its_own_pump
  Scenario: A stalled capability, quiescence or consumer never blocks physical GO and STOP and a stale result is never committed
    Given a simulated provider whose preparation, quiescence or a snapshot consumer is blocked
    When physical GO or STOP is submitted, or the epoch changes before the result arrives
    Then the physical command completes while the slow step is still blocked, a stale result is dropped, and a failed quiescence never yields PERFORMANCE

  @status:implemented @spec:§4.1 @spec:§8.10.8 @adr:0012 @adr:0016 @adr:0023 @test:tests.test_controller_remediation2.ForegroundIdlenessTests.test_an_active_audition_or_capture_is_not_safely_idle @test:tests.test_controller_remediation2.ForegroundIdlenessTests.test_a_mode_transition_is_refused_during_an_active_audition_and_changes_nothing @test:tests.test_controller_remediation2.ForegroundIdlenessTests.test_a_mode_transition_is_refused_during_an_active_capture @test:tests.test_controller_remediation2.ForegroundIdlenessTests.test_the_appliance_side_request_cannot_bypass_the_rule @test:tests.test_controller_remediation2.ForegroundIdlenessTests.test_entering_performance_with_a_foreground_operation_is_refused_without_cancelling_anything @test:tests.test_controller_remediation2.ForegroundIdlenessTests.test_a_foreground_operation_that_appears_during_quiescence_still_blocks_performance @test:tests.test_controller_remediation2.ForegroundIdlenessTests.test_background_and_pending_jobs_are_not_foreground_audio @test:tests.test_controller_remediation2.ForegroundIdlenessTests.test_mode_transitions_never_start_audio_or_capture @test:tests.test_controller_remediation2.ForegroundIdlenessTests.test_the_deployed_performance_only_appliance_is_unchanged
  Scenario: An active simulated foreground operation makes the appliance not safely idle and no mode change abandons it
    Given a simulated CREATIVE mode with an active audition or capture
    When a mode change is requested through the protocol or directly of the appliance
    Then it is refused, mode, epoch and activity are unchanged, physical STOP still ends the operation, the same request is then admitted, and background or pending jobs never count as foreground

  @status:implemented @spec:§10.3 @spec:§10.4 @adr:0016 @adr:0023 @test:tests.test_controller_remediation2.DelayedCommitTests.test_a_delayed_earlier_selection_cannot_overwrite_a_newer_one @test:tests.test_controller_remediation2.DelayedCommitTests.test_the_same_conflict_across_two_sessions @test:tests.test_controller_remediation2.DelayedCommitTests.test_independent_operations_do_not_invalidate_each_other @test:tests.test_controller_remediation2.DelayedCommitTests.test_a_read_only_inspection_never_supersedes_or_is_superseded @test:tests.test_controller_remediation2.DelayedCommitTests.test_a_delayed_result_against_an_obsolete_applicable_revision_cannot_commit @test:tests.test_controller_remediation2.DelayedCommitTests.test_a_slow_conflicting_preparation_never_blocks_the_physical_path @test:tests.test_controller_remediation2.DelayedCommitTests.test_lifecycle_state_is_bounded_and_reclaimed @test:tests.test_controller_remediation2.DelayedCommitTests.test_a_disconnect_does_not_cancel_an_admitted_delayed_selection_but_it_cannot_overwrite_a_newer_one
  Scenario: A delayed earlier result never overwrites a newer authoritative decision on the same state
    Given two admitted operations on the same simulated state whose preparation finishes in reverse order
    When the later-admitted one commits first and the earlier one then completes
    Then the earlier one reports OPERATION_SUPERSEDED, the newer selection stays, unrelated operations are unaffected and the physical path never waits

  @status:implemented @spec:A24 @adr:0023 @test:tests.test_controller_remediation2.AdmittedProposalTests.test_a_disconnect_after_admission_but_before_execution_does_not_discard_the_proposal @test:tests.test_controller_remediation2.AdmittedProposalTests.test_a_disconnect_during_the_filesystem_write_preserves_the_lifecycle @test:tests.test_controller_remediation2.AdmittedProposalTests.test_the_admitted_proposal_cannot_be_discarded_replaced_or_substituted @test:tests.test_controller_remediation2.AdmittedProposalTests.test_a_disconnect_before_admission_applies_nothing_and_drops_the_proposal @test:tests.test_controller_remediation2.AdmittedProposalTests.test_a_failure_after_admission_releases_the_reservation_and_reports_the_real_outcome
  Scenario: An admitted configuration apply owns its exact proposal
    Given a confirmed apply admitted as a transaction
    When the originating controller disconnects, or another actor tries to discard or replace the proposal
    Then the transaction completes or fails by its own lifecycle, the reservation is released on every path, and a disconnect before admission applies nothing

  @status:implemented @spec:A26 @adr:0023 @test:tests.test_controller_remediation2.NestedSnapshotTests.test_a_complete_snapshot_with_every_nested_structure_is_accepted @test:tests.test_controller_remediation2.NestedSnapshotTests.test_malformed_nested_values_are_rejected_and_never_replace_or_refresh_accepted_state @test:tests.test_controller_remediation2.NestedSnapshotTests.test_an_invalid_snapshot_never_refreshes_freshness @test:tests.test_controller_remediation2.NestedSnapshotTests.test_valid_absent_optional_values_are_accepted @test:tests.test_controller_remediation2.NestedSnapshotTests.test_the_accepted_nested_snapshot_is_immutable @test:tests.test_controller_remediation2.NestedSnapshotTests.test_a_snapshot_cannot_establish_and_a_welcome_must_be_a_genuine_first_message @test:tests.test_controller_remediation2.NestedSnapshotTests.test_the_provider_cannot_inject_unbounded_or_malformed_activity
  Scenario: Every nested part of a snapshot is validated before it can become authoritative
    Given snapshots with malformed activity, configuration, staged-change, revision or operation values
    When a receiver is offered them
    Then each is rejected as invalid without replacing the accepted state or refreshing freshness, and a complete snapshot is accepted immutably

  @status:implemented @spec:§8.10.7 @adr:0023 @test:tests.test_controller_remediation2.SessionPolicyTests.test_all_four_combinations_are_representable_and_independent @test:tests.test_controller_remediation2.SessionPolicyTests.test_deferred_capture_refuses_incompatible_generation_whatever_the_organisation @test:tests.test_controller_remediation2.SessionPolicyTests.test_immediate_rendering_is_not_batch_but_never_starts_a_job_beside_a_capture @test:tests.test_controller_remediation2.SessionPolicyTests.test_immediate_rendering_remains_bounded_by_the_queue_limit @test:tests.test_controller_remediation2.SessionPolicyTests.test_changing_the_organisation_never_changes_the_rendering_policy @test:tests.test_controller_remediation2.SessionPolicyTests.test_an_unspecified_rendering_policy_is_recorded_as_unspecified_never_inferred @test:tests.test_controller_remediation2.SessionPolicyTests.test_invalid_organisation_or_rendering_policy_is_rejected @test:tests.test_controller_remediation2.SessionPolicyTests.test_explicit_foreground_stop_behaviour_is_unchanged
  Scenario: Session organisation and rendering policy are independent
    Given simulated sessions that are planned or exploratory and immediate or deferred
    When capture and generation are requested
    Then only a deferred session refuses generation during capture, an immediate one does not run it beside the capture, nothing is inferred from the organisation and STOP behaves the same

  @status:implemented @spec:A24 @adr:0023 @test:tests.test_controller_remediation3.OrphanedProposalTests.test_disconnect_after_admission_then_success_applies_and_leaves_nothing @test:tests.test_controller_remediation3.OrphanedProposalTests.test_a_disconnected_owner_leaves_no_proposal_after_an_unchanged_verified_failure @test:tests.test_controller_remediation3.OrphanedProposalTests.test_a_disconnected_owner_leaves_no_proposal_after_a_verified_restoration @test:tests.test_controller_remediation3.OrphanedProposalTests.test_no_proposal_is_transferred_or_retried_on_reconnection @test:tests.test_controller_remediation3.OrphanedProposalTests.test_a_connected_owner_keeps_its_failed_proposal_and_can_discard_it @test:tests.test_controller_remediation3.OrphanedProposalTests.test_an_unexpected_exception_releases_the_reservation_and_the_pin @test:tests.test_controller_remediation3.OrphanedProposalTests.test_an_unexpected_exception_after_the_owner_left_also_leaves_nothing @test:tests.test_controller_remediation3.OrphanedProposalTests.test_recovery_required_stays_fail_closed
  Scenario: A failed admitted configuration transaction leaves no proposal under a closed session
    Given an admitted apply whose owner disconnects and whose filesystem step then fails
    When a new controller session connects
    Then it can stage a new change, nothing was transferred or retried, the reservation and pin were released, and recovery-required still blocks every session

  @status:implemented @spec:A26 @adr:0016 @adr:0023 @test:tests.test_controller_remediation3.AdmissionIoBoundaryTests.test_successful_admission_and_application_do_no_io_under_the_lock @test:tests.test_controller_remediation3.AdmissionIoBoundaryTests.test_a_discarded_proposal_is_refused_without_io_under_the_lock @test:tests.test_controller_remediation3.AdmissionIoBoundaryTests.test_changed_ownership_is_refused_without_io_under_the_lock @test:tests.test_controller_remediation3.AdmissionIoBoundaryTests.test_recovery_required_is_refused_without_io_under_the_lock @test:tests.test_controller_remediation3.AdmissionIoBoundaryTests.test_an_exception_during_proposal_admission_strands_nothing @test:tests.test_controller_remediation3.AdmissionIoBoundaryTests.test_other_configuration_refusals_read_the_revision_outside_the_lock_too
  Scenario: Configuration admission and its refusals perform no filesystem I/O under the arbitration lock
    Given an instrumented filesystem adapter and a proposal discarded, re-owned or blocked after the pre-reads
    When the apply is admitted or refused
    Then no adapter method runs with the lock held, the response still carries the revision, and no reservation or pin leaks


  # ---- V4.1 storage operations in the admission matrix ----

  @status:implemented @spec:A105 @spec:§10.4 @adr:0023 @test:tests.test_controller_admission.MatrixRepresentationTests.test_every_matrix_row_is_represented_and_every_represented_row_is_in_the_matrix @test:tests.test_controller_admission.MatrixRepresentationTests.test_modes_idle_playback_and_refusal_codes_equal_the_matrix @test:tests.test_storage_controller.InspectionTests.test_a_reader_may_inspect_but_not_reclaim @test:tests.test_storage_controller.InspectionTests.test_request_bounds_hold
  Scenario: Storage operations are rows of the single admission matrix
    Given the storage inspections and the reclamation operations
    When they are compared with the specification matrix
    Then the reclamation row equals the matrix and read-only inspection stays admitted in every mode with no mutation right

  @status:implemented @spec:A104 @spec:§11.5.2 @adr:0023 @test:tests.test_storage_controller.InspectionTests.test_the_v1_status_surface_is_unchanged_by_storage @test:tests.test_storage_isolation.StorageIsolationTests.test_the_playback_hid_and_state_paths_do_not_mention_storage_policy @test:tests.test_storage_isolation.StorageIsolationTests.test_the_storage_package_walks_no_directory_opens_no_file_and_starts_no_thread @test:tests.test_storage_isolation.StorageIsolationTests.test_the_deployed_configuration_and_entry_point_gain_no_storage_setting
  Scenario: The storage indicator needs no new snapshot member and leaves cue.status v1 unchanged
    Given a controller snapshot and the deployed status contract
    When storage is inspected
    Then the snapshot gains no member, the deployed runtime does not import the storage policy on its playback path and the configuration gains no setting

  # ---- V4.2 ----

  @status:implemented @spec:A104 @spec:A106 @adr:0023 @adr:0020 @test:tests.test_store_controller.ControllerTests.test_inspect_library_reports_the_persisted_library_selection_and_integrity @test:tests.test_store_controller.ControllerTests.test_nothing_is_overstated_and_nothing_sensitive_is_exposed @test:tests.test_store_controller.ControllerTests.test_one_domain_revision_serves_the_library_and_the_storage_provider @test:tests.test_store_controller.ControllerTests.test_reclamation_stays_unavailable_and_no_simulated_executor_becomes_deletion @test:tests.test_store_controller.ControllerTests.test_inspection_in_performance_never_blocks_and_changes_nothing
  Scenario: The persisted library is inspected through the protocol without overstating capability
    Given a durable library with a published and selected build
    When a controller inspects the library and the storage in any mode
    Then it reads an immutable snapshot with one domain revision, songs, setlists, builds, selection, integrity and storage state without paths or digests
    And publish, activate, rollback, export, restore, archive and remove are reported unavailable and nothing is changed

  # ---- Semantic management of rehearsal, timing and gain (ADR 0023 Accepted; ADR 0038 to 0041 Accepted). Planned ----

  @status:planned @spec:A121 @adr:0039 @adr:0023
  Scenario: Rehearsal, timing profile, gain and timing behaviour commands are semantic, validated and authoritative on the core
    Given a simulated controller
    When it requests each operation of the matrix for rehearsal, timing profiles, layer gain and timing behaviour
    Then each is validated, admitted or refused on the appliance with a stable reason and hiding a control on the device is never the enforcement

  @status:planned @spec:A121 @adr:0038 @adr:0039
  Scenario: No manual BPM, tap tempo or new pedal gesture is ever required
    Given the operator is performing or rehearsing
    When a timing-sensitive cue is played
    Then no BPM entry, tap tempo, chord, long press or additional pedal action is required and GO and STOP are sufficient for linear operation

  @status:planned @spec:A121 @adr:0038 @adr:0023
  Scenario: The display shows musical timing guidance and never raw internals during performance
    Given a timing-sensitive cue in the main playback view
    When the timing state changes
    Then the view shows following band, acquiring timing, reference unavailable or approved fallback active in plain words and the existing read-only status contract is unchanged

  @status:planned @spec:A121 @adr:0023
  Scenario: This specification adds no controller wire operation
    Given the controller protocol registry
    When the refinement is reviewed
    Then no new wire operation or reason code is defined by it and the names used are illustrative until an implementing milestone owns them
