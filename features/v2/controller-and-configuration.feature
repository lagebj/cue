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
