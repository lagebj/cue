# Cue V2 behavioural scenarios: protected assets, automatic bounded storage and recoverable operations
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

Feature: Asset lifecycle, storage bounds, publication, backup and rollback

  @status:implemented @spec:A21 @spec:A22 @adr:0020 @test:tests.test_store_admission.LifecycleTests.test_admission_refuses_before_anything_is_written @test:tests.test_store_admission.LifecycleTests.test_a_category_ceiling_is_honoured_and_no_speculative_ceiling_is_applied_by_default @test:tests.test_store_admission.LifecycleTests.test_an_unknown_filesystem_state_is_never_read_as_free_space @test:tests.test_store_admission.LifecycleTests.test_every_write_is_admitted_and_its_actual_bytes_are_accounted_without_residue @test:tests.test_store_admission.LifecycleTests.test_the_peak_footprint_includes_metadata_and_staging @test:tests.test_store_admission.LifecycleTests.test_expansion_is_explicit_when_the_catalog_outgrows_its_estimate
  Scenario: Writes are admitted against category and global limits
    Given the retention and publication categories and the global free-space reserve
    When retaining audio, publishing a build or selecting a performance would exceed either
    Then it is refused before anything is written with stable reasons and committed state is untouched
    # V4.2 covers the real persistence writers; capture and render admission arrive with V7

  @status:implemented @spec:A20 @spec:A21 @spec:§5.2 @adr:0020 @test:tests.test_store_publication.SelectionTests.test_activation_is_refused_for_a_missing_asset_and_for_an_unknown_build @test:tests.test_store_publication.SelectionTests.test_activation_is_refused_for_a_damaged_or_replaced_manifest @test:tests.test_store_publication.SelectionTests.test_rollback_is_refused_when_the_previous_closure_is_damaged_and_changes_nothing @test:tests.test_store_publication.SelectionTests.test_activation_is_explicit_idle_only_and_silent
  Scenario: A prepared show is not activated until its assets are protected and recoverable
    Given a published build whose dependency closure is incomplete, unverified or not protected
    When activation is requested while idle
    Then it is refused with the missing precondition and the active build is unchanged

  @status:implemented @spec:A22 @spec:§11.1 @adr:0020 @test:tests.test_store_admission.SharedFilesystemTests.test_cache_and_store_report_disjoint_categories_and_identical_audio_is_two_physical_copies @test:tests.test_store_admission.SharedFilesystemTests.test_no_hardlink_or_coupling_weakens_independent_eviction @test:tests.test_store_admission.SharedFilesystemTests.test_a_cache_import_and_a_store_transaction_cannot_write_at_the_same_time @test:tests.test_store_admission.SharedFilesystemTests.test_concurrent_admissions_cannot_oversubscribe_the_known_reservations @test:tests.test_store_compat.StructuralTests.test_the_store_has_no_configuration_key_and_the_cache_keys_are_unchanged
  Scenario: The USB cache is accounted inside the shared storage policy
    Given the existing USB cache and the durable library on one filesystem
    When admission is evaluated and each side writes
    Then one ledger counts the cache once as a category and each physical copy once, the global free-space reserve applies, their writers are serialised and the existing cache settings keep their meaning
    # Not wired into the deployed appliance: the importer does not attach to the shared authority (no V2 dependency of ordinary playback)

  @status:implemented @spec:A22 @adr:0020 @test:tests.test_store_retention.RetentionTests.test_active_and_previous_builds_are_protected_roots @test:tests.test_store_retention.RetentionTests.test_a_song_outside_every_setlist_survives_housekeeping @test:tests.test_store_retention.RetentionTests.test_retained_content_is_never_removed_by_age_inactivity_or_absence_from_a_setlist @test:tests.test_store_retention.RetentionTests.test_collection_stops_when_any_root_cannot_be_understood
  Scenario: Protected assets are never evicted
    Given active and previous published builds, retained songs and pinned assets
    When housekeeping runs under storage pressure
    Then only staging, uncommitted transaction residue and objects no root names are reclaimed, nothing retained is touched and new work is refused when admission fails

  @status:implemented @requires-hardware @spec:A21 @adr:0020 @test:tests.test_store_recovery.DeathAtEveryBoundaryTests.test_commit_library @test:tests.test_store_recovery.DeathAtEveryBoundaryTests.test_publish_build @test:tests.test_store_recovery.DeathAtEveryBoundaryTests.test_activate @test:tests.test_store_recovery.DeathAtEveryBoundaryTests.test_rollback @test:tests.test_store_recovery.DeathAtEveryBoundaryTests.test_the_commit_point_is_exactly_the_rename @test:tests.test_store_recovery.DeathAtEveryBoundaryTests.test_initialisation_is_resumable_after_death_at_every_boundary @test:tests.test_store_recovery.EnospcAtEveryWriteTests.test_commit_library @test:tests.test_store_recovery.EnospcAtEveryWriteTests.test_publish_build @test:tests.test_store_recovery.EnospcAtEveryWriteTests.test_activate @test:tests.test_store_recovery.EnospcAtEveryWriteTests.test_rollback
  Scenario: Crash or full disk at every boundary leaves the previous build intact
    Given a real child process killed, or ENOSPC injected, at each retention, publication, activation and rollback boundary
    When the appliance recovers
    Then the old valid state or the fully committed new state stands, no partial revision exists or is selected, recovery is idempotent and committed content is never deleted
    # Process death and injected ENOSPC on the devcontainer filesystem; power loss and ENOSPC on the OptiPlex SSD (A21, A22) are NOT RUN
    # Capture and render boundaries arrive with V7

  @status:planned @spec:A22 @adr:0020
  Scenario: Storage growth is bounded over repeated sessions
    Given many imports, takes, candidates and logs
    When the stress run completes
    Then usage stays inside every ceiling and the reserve

  @status:planned @spec:A23 @adr:0020
  Scenario: Deleting a referenced asset is rejected
    Given an asset referenced by a published build
    When deletion is requested
    Then it is rejected with the references listed

  @status:planned @spec:A23 @adr:0020
  Scenario: Explicit backup and restore are verified and never write to the source USB
    Given a selected project and a separate writable backup device confirmed by the operator
    When it is exported and restored into a fresh instance
    Then checksums verify, the source import USB is not written and the restore does not activate or overwrite anything silently

  @status:implemented @spec:A20 @adr:0020 @test:tests.test_store_publication.SelectionTests.test_rollback_selects_the_previous_performance_and_preserves_the_library @test:tests.test_store_publication.SelectionTests.test_rollback_without_a_previous_is_refused_visibly @test:tests.test_store_publication.SelectionTests.test_rollback_is_refused_when_the_previous_closure_is_damaged_and_changes_nothing
  Scenario: Rollback activates the previous valid build while idle
    Given an active build and a valid previous build
    When the operator rolls back while idle
    Then the previous build becomes active without audio

  @status:hardware @spec:A32
  Scenario: Operator-run deployment and rollback keep the original USB workflow
    Given an operator-approved deployment
    When it is deployed and rolled back
    Then the previous release still runs the USB-only workflow and nothing plays or reboots automatically

  # ---- V4.1 (owner decisions of 2026-12-26, spec 11.5): storage visibility, admission, operator management ----

  @status:implemented @spec:A104 @spec:§11.5.2 @adr:0020 @test:tests.test_storage_policy.HealthBoundaryTests.test_85_and_95_percent_are_exact_boundaries @test:tests.test_storage_policy.HealthBoundaryTests.test_percentage_is_of_the_measured_capacity_not_the_nominal_ssd @test:tests.test_storage_policy.HealthBoundaryTests.test_displayed_percent_never_shows_a_threshold_that_was_not_crossed
  Scenario: Storage health uses the measured capacity and the owner-approved thresholds
    Given a filesystem that measures less than the nominal SSD size
    When usage is evaluated at, just below and just above 85 % and 95 %
    Then the level is NORMAL below 85 %, LOW from 85 % and CRITICAL from 95 % of the measured capacity, and a threshold is never displayed as crossed when it was not

  @status:implemented @spec:A104 @spec:§11.5.2 @adr:0020 @test:tests.test_storage_policy.HealthBoundaryTests.test_reserve_reached_before_the_percentage_boundary_is_critical_and_restricted_at_once
  Scenario: Reaching the protected reserve is critical before the percentage boundary
    Given a filesystem at 86 % used whose free space is below the protected reserve
    When health is evaluated
    Then it is CRITICAL with cause reserve and admission is restricted immediately, without waiting for 95 %

  @status:implemented @spec:A104 @spec:§11.5.2 @adr:0020 @test:tests.test_storage_policy.HealthBoundaryTests.test_the_indicator_separates_the_distinct_quantities_and_never_blocks @test:tests.test_storage_policy.HealthBoundaryTests.test_pending_reservations_restrict_admission_without_changing_physical_health @test:tests.test_storage_policy.HealthBoundaryTests.test_filesystem_usage_uses_physical_free_and_admission_uses_available
  Scenario: The indicator separates free, reserved, pending and available space
    Given a filesystem with a reserve, pending reservations and root-reserved blocks
    When the indicator is produced
    Then physical free space, the protected reserve, pending reservations and the space available for new work are distinct values and the indicator is never blocking

  @status:implemented @spec:A104 @spec:§11.5.2 @adr:0020 @test:tests.test_storage_policy.UnknownStateTests.test_never_measured_is_unknown_not_zero_use_unlimited_or_healthy @test:tests.test_storage_policy.UnknownStateTests.test_a_stale_reading_is_unknown_after_the_snapshot_freshness_rule @test:tests.test_storage_policy.UnknownStateTests.test_a_failed_measurement_removes_the_reading_and_refuses_new_work @test:tests.test_storage_policy.UnknownStateTests.test_implausible_readings_are_failures @test:tests.test_storage_controller.InspectionTests.test_a_stale_reading_is_reported_unknown_through_the_protocol
  Scenario: Missing, failed or stale storage information is UNKNOWN
    Given a storage reading that was never taken, failed, is implausible or is older than the snapshot freshness rule
    When health and admission are evaluated
    Then the level is UNKNOWN with no zero use, unlimited space or healthy state and new work is refused

  @status:implemented @spec:A104 @spec:§11.5.2 @adr:0023 @test:tests.test_storage_controller.InspectionTests.test_the_indicator_is_available_in_every_mode @test:tests.test_storage_controller.InspectionTests.test_inspection_during_playback_changes_nothing_and_never_touches_the_disk @test:tests.test_storage_controller.InspectionTests.test_the_appliance_without_a_storage_capability_reports_unavailable_never_a_healthy_state @test:tests.test_storage_controller.InspectionTests.test_a_reader_may_inspect_but_not_reclaim
  Scenario: Storage is inspected read-only in every mode including PERFORMANCE
    Given the appliance in PERFORMANCE, CREATIVE or MANAGEMENT
    When a controller inspects storage
    Then the indicator is returned, nothing is started, stopped or advanced, the disk is not touched and an appliance without the capability reports unavailable

  @status:implemented @spec:A104 @spec:§11.5.2 @adr:0023 @test:tests.test_storage_controller.InspectionTests.test_storage_pressure_never_stops_or_blocks_playback_or_navigation @test:tests.test_storage_controller.InspectionTests.test_physical_go_and_stop_are_not_delayed_by_a_stalled_storage_collector @test:tests.test_storage_controller.InspectionTests.test_warnings_are_status_not_modal_dialogs @test:tests.test_storage_policy.MeasurementIsolationTests.test_reading_the_current_state_never_measures_and_a_stalled_filesystem_cannot_block_it
  Scenario: Storage pressure and warnings never interrupt or obstruct playback
    Given critical storage pressure or a stalled storage collector during PERFORMANCE
    When GO, STOP and navigation are used
    Then they are accepted without delay, no cue is interrupted and the warning is a non-blocking status

  @status:implemented @spec:A22 @spec:A58 @spec:§11.5.5 @adr:0020 @test:tests.test_storage_cache.CacheKeysKeepTheirMeaningTests.test_the_policy_is_derived_from_the_existing_cache_keys_and_nothing_else @test:tests.test_storage_cache.CacheKeysKeepTheirMeaningTests.test_the_cache_and_the_shared_rule_refuse_for_the_same_reasons_in_the_same_words @test:tests.test_storage_cache.CacheKeysKeepTheirMeaningTests.test_a_ledger_over_the_same_policy_agrees_with_the_cache_on_the_boundary @test:tests.test_storage_cache.CacheKeysKeepTheirMeaningTests.test_automatic_disposable_cleanup_is_unchanged_by_the_shared_policy
  Scenario: Existing cache settings keep their meaning inside the shared policy
    Given the existing cache keys and the shared storage policy
    When a request is admitted or refused by either
    Then the cache is one category, its keys are the reserve and the category limits, both refuse for the same reasons in the same words and automatic disposable cleanup is unchanged

  @status:implemented @spec:A22 @spec:§11.5.5 @adr:0020 @test:tests.test_storage_policy.SharedAssetAccountingTests.test_a_shared_asset_is_counted_once @test:tests.test_storage_policy.SharedAssetAccountingTests.test_novel_bytes_charges_only_content_not_already_stored @test:tests.test_storage_review.ViewTests.test_categories_never_count_a_byte_twice
  Scenario: Shared assets are counted once
    Given two songs that reference the same stored asset
    When storage is accounted and a new import is costed
    Then the asset is counted once in usage and categories and content already stored costs nothing again

  @status:implemented @spec:A22 @spec:A58 @spec:§11.5.5 @adr:0020 @test:tests.test_storage_policy.AdmissionTests.test_concurrent_reservations_cannot_oversubscribe @test:tests.test_storage_policy.AdmissionTests.test_peak_footprint_includes_staging_and_temporary_bytes @test:tests.test_storage_policy.AdmissionTests.test_pending_reservations_count_against_later_requests_and_release_restores_room @test:tests.test_storage_policy.AdmissionTests.test_the_number_of_outstanding_reservations_is_bounded
  Scenario: Concurrent reservations cannot oversubscribe and peak footprints include staging
    Given several operations requesting space at the same time, with staging and temporary bytes beyond their final size
    When they are admitted
    Then the sum of pending peak footprints never exceeds the admissible space and a request that fits finally but not at its peak is refused

  @status:implemented @spec:A22 @spec:§11.5.5 @adr:0020 @test:tests.test_storage_policy.AdmissionTests.test_global_reserve_and_category_ceiling_are_enforced_independently @test:tests.test_storage_policy.AdmissionTests.test_ceilings_are_limits_not_allocations @test:tests.test_storage_policy.AdmissionTests.test_category_ceiling_counts_pending_work_too @test:tests.test_storage_policy.AdmissionTests.test_item_ceiling_is_a_separate_limit @test:tests.test_storage_policy.AdmissionTests.test_malformed_requests_and_unknown_categories_are_refused_with_stable_codes @test:tests.test_storage_policy.AdmissionTests.test_future_categories_need_no_engine_to_exist
  Scenario: Category ceilings and the global reserve are enforced independently with stable reasons
    Given a category ceiling and a global reserve
    When requests violate one, the other or both
    Then each is refused with its own stable machine-readable reason, ceilings are limits not allocations and a future category needs no engine

  @status:implemented @spec:A22 @spec:§11.5.5 @adr:0020 @test:tests.test_storage_policy.AdmissionTests.test_external_growth_between_admission_and_write_stops_the_work_safely @test:tests.test_storage_policy.AdmissionTests.test_recheck_with_a_failed_measurement_refuses
  Scenario: External filesystem growth or a failed measurement stops new work safely
    Given another process fills the disk or the measurement fails after admission
    When the work rechecks the reserve
    Then it is refused with a stable reason and nothing is deleted or evicted to make room

  # ---- operator-facing storage management (spec 11.5.3, A105) ----

  @status:implemented @spec:A105 @spec:A48 @spec:§11.5.3 @adr:0020 @test:tests.test_storage_review.ViewTests.test_entities_speak_of_songs_and_never_of_paths_or_hashes @test:tests.test_storage_review.ViewTests.test_usage_outside_cue_is_reported_and_is_never_reclaimable_through_cue @test:tests.test_storage_review.ViewTests.test_all_distinct_quantities_are_present @test:tests.test_storage_review.ViewTests.test_the_summary_with_unknown_storage_shows_unknown_never_a_healthy_zero @test:tests.test_storage_review.ViewTests.test_entities_are_bounded @test:tests.test_storage_review.ViewTests.test_an_uncollected_inventory_is_reported_as_unavailable_not_empty @test:tests.test_storage_review.ViewTests.test_category_labels_are_operator_words @test:tests.test_storage_review.StatesAndProtectionTests.test_a_song_in_the_current_performance_is_protected_and_not_eligible @test:tests.test_storage_review.StatesAndProtectionTests.test_previous_performance_other_setlist_pinned_and_in_use_each_protect @test:tests.test_storage_review.StatesAndProtectionTests.test_kept_for_editing_is_reported_and_is_not_a_protection
  Scenario: Storage is presented as musical entities with protection states
    Given songs, setlists, drafts and backups
    When the logical storage view is produced
    Then it speaks of songs and states, never paths or hashes, categories are not double-counted, outside usage is not reclaimable and an uncollected inventory is unavailable not empty

  @status:implemented @spec:A105 @spec:A48 @spec:§11.5.3 @adr:0020 @test:tests.test_storage_review.ReclaimReviewTests.test_protected_material_cannot_be_selected_for_removal @test:tests.test_storage_review.RevalidationTests.test_confirmation_never_overrides_a_protection @test:tests.test_storage_controller.DestructiveOperationTests.test_protected_material_is_refused_even_with_every_confirmation
  Scenario: Protected material cannot be selected for removal and no confirmation overrides it
    Given a song in the current performance
    When its removal is reviewed and confirmed with every confirmation
    Then it is refused as referenced and nothing is removed

  @status:implemented @spec:A105 @spec:A23 @spec:§11.5.3 @adr:0020 @test:tests.test_storage_review.ReclaimReviewTests.test_a_shared_asset_is_not_reclaimed_while_another_song_still_needs_it @test:tests.test_storage_review.ReclaimReviewTests.test_batch_selection_does_not_double_count_a_shared_asset @test:tests.test_storage_review.ReclaimReviewTests.test_a_removal_frees_only_what_nothing_else_holds @test:tests.test_storage_review.ReclaimReviewTests.test_the_review_selects_nothing_and_offers_no_default_action @test:tests.test_storage_review.ReclaimReviewTests.test_malformed_selections_are_refused @test:tests.test_storage_review.ReclaimReviewTests.test_only_explicitly_disposable_candidates_are_removable_in_bulk @test:tests.test_storage_review.ReclaimReviewTests.test_an_asset_held_by_a_retained_take_is_not_freed_by_removing_a_candidate @test:tests.test_storage_review.ReclaimReviewTests.test_operations_are_kind_specific @test:tests.test_storage_review.DomainAdapterTests.test_inventory_is_derived_from_the_domain_library_with_shared_content_stored_once
  Scenario: Reclaimable space counts physical bytes once, including in a batch
    Given songs that share a stored asset
    When single removals and a batch are reviewed
    Then a shared asset is not reclaimed while another song needs it, a batch frees it once and only because both go, and the figure is never the sum of logical sizes

  @status:implemented @spec:A105 @spec:§11.5.3 @adr:0020 @test:tests.test_storage_review.RevalidationTests.test_an_unchanged_review_revalidates @test:tests.test_storage_review.RevalidationTests.test_each_kind_of_change_invalidates_the_review @test:tests.test_storage_review.RevalidationTests.test_a_different_review_id_or_selection_is_stale_or_invalid @test:tests.test_storage_controller.DestructiveOperationTests.test_a_review_made_stale_by_a_change_is_refused_with_a_fresh_review_offered @test:tests.test_storage_controller.DestructiveOperationTests.test_a_revision_change_between_review_and_confirmation_invalidates_it @test:tests.test_storage_controller.DestructiveOperationTests.test_a_confirmation_does_not_transfer_to_another_selection
  Scenario: A stale review invalidates the confirmation and a fresh review is needed
    Given a reviewed and confirmed removal whose protection, coverage, references or revision then change
    When the removal is attempted
    Then it is refused as stale and nothing is removed

  @status:implemented @spec:A105 @spec:A52 @spec:§11.5.3 @adr:0016 @adr:0023 @test:tests.test_storage_controller.DestructiveOperationTests.test_removal_is_refused_outside_management_without_changing_anything @test:tests.test_storage_controller.DestructiveOperationTests.test_removal_is_refused_while_busy @test:tests.test_storage_controller.DestructiveOperationTests.test_without_an_executor_the_operations_report_unavailable_and_never_success @test:tests.test_storage_controller.DestructiveOperationTests.test_a_reviewed_removal_needs_a_fresh_revision_and_a_confirmation_and_then_applies @test:tests.test_storage_controller.DestructiveOperationTests.test_disposable_candidates_are_removed_with_the_remove_operation
  Scenario: Destructive storage operations are MANAGEMENT-only, idle-only and never claim success without a capability
    Given a reviewed removal
    When it is requested in PERFORMANCE or CREATIVE, while busy, without a revision, without a capability and with one
    Then it is refused by mode and idleness, needs a fresh revision and a confirmation, reports unavailable when the capability is absent and applies only through the simulated executor

  @status:implemented @spec:A104 @spec:A105 @spec:§11.5.3 @adr:0023 @test:tests.test_storage_cache.BreakdownTests.test_the_breakdown_separates_retained_obsolete_staging_and_measurement_bytes @test:tests.test_storage_cache.BreakdownTests.test_the_breakdown_never_changes_anything
  Scenario: The cache breakdown and the inspections touch nothing
    Given a cache with retained, obsolete and staging bytes
    When the collector measures it
    Then the parts are reported, only disposable technical bytes are called disposable and nothing changes

  # ---- planned for V4.2: publication, activation, rollback, recovery, pinned gains (ADR 0020; technology ADR 0036 is Accepted, schema undecided) ----

  @status:implemented @spec:A20 @spec:§11.5.6 @adr:0020 @adr:0022 @test:tests.test_store_publication.PinnedGainTests.test_the_exact_gain_and_its_provenance_are_pinned_and_survive_restart @test:tests.test_store_publication.PinnedGainTests.test_a_later_policy_cannot_change_an_existing_build_and_a_new_publication_may_differ @test:tests.test_store_publication.PinnedGainTests.test_disabled_normalisation_pins_unity_and_records_it @test:tests.test_store_publication.PinnedGainTests.test_original_audio_bytes_are_never_modified_and_no_normalised_copy_is_made @test:tests.test_store_publication.PinnedGainTests.test_an_unplayable_or_foreign_or_inconsistent_decision_refuses_publication @test:tests.test_store_publication.PinnedGainTests.test_a_bypassed_asset_is_pinned_at_unity_without_claiming_a_verified_ceiling @test:tests.test_store_publication.PinnedGainTests.test_a_tampered_pinned_gain_is_not_loaded
  Scenario: A published build pins the approved normalisation gain with its provenance
    Given an asset measured and given an approved playback gain under one normalisation policy
    When the build is published and the normalisation configuration is later changed
    Then the build keeps the exact approved gain, the asset identity and the measurement and policy provenance and only re-publication can change them

  @status:implemented @requires-hardware @spec:A20 @spec:A21 @spec:§11.5.6 @adr:0020 @test:tests.test_store_publication.SelectionTests.test_the_playback_plan_of_legacy_cues_is_the_pinned_build_in_order @test:tests.test_store_publication.SelectionTests.test_rollback_selects_the_previous_performance_and_preserves_the_library @test:tests.test_store_compat.StructuralTests.test_the_store_depends_only_on_the_standard_library_and_pure_cue_modules
  Scenario: Published builds are independent of creative components
    Given an active and a previous published build and no creative engine, instrument or model
    When the appliance starts
    Then both builds resolve to their own verified bytes and pinned gains and rollback while idle swaps them without audio
    # Physical playback of a persistent selection stays gated by V5 (composite scheduling) and audio qualification

  # ---- V4.1 review remediation (PR 27, findings F02 to F04, owner decisions) ----

  @status:implemented @spec:A104 @spec:A22 @spec:§11.5.5 @adr:0020 @test:tests.test_storage_accounting.ReviewedReproductionTests.test_a_committed_write_is_not_forgotten_before_the_next_reading @test:tests.test_storage_accounting.ReviewedReproductionTests.test_health_reports_the_same_available_space_as_admission @test:tests.test_storage_accounting.ReviewedReproductionTests.test_a_reading_after_the_commit_includes_it_and_is_not_counted_twice @test:tests.test_storage_accounting.ReviewedReproductionTests.test_a_reading_that_began_before_the_commit_cannot_restore_capacity @test:tests.test_storage_accounting.ReviewedReproductionTests.test_a_delayed_usage_scan_cannot_overwrite_a_newer_scan_or_lose_commits @test:tests.test_storage_accounting.ReservationLimitsTests.test_commit_cannot_exceed_the_reservation @test:tests.test_storage_accounting.ReservationLimitsTests.test_growth_needs_a_successful_expansion @test:tests.test_storage_accounting.ReservationLimitsTests.test_peak_footprint_counts_against_the_category_ceiling @test:tests.test_storage_accounting.ReservationLimitsTests.test_failure_with_remaining_staging_keeps_those_bytes_counted @test:tests.test_storage_accounting.ReservationLimitsTests.test_cancellation_with_everything_reclaimed_gives_everything_back @test:tests.test_storage_accounting.ReservationLimitsTests.test_recheck_sees_external_growth_and_unknown_state @test:tests.test_storage_accounting.ConcurrencyTests.test_admission_and_commit_races_never_oversubscribe @test:tests.test_storage_accounting.ConcurrencyTests.test_measurement_and_reservation_races
  Scenario: A committed write is not forgotten before the next filesystem reading
    Given a 100 GiB filesystem with a 20 GiB reserve, a committed 60 GiB write and a reading that predates it
    When another 60 GiB reservation is requested, a delayed collector result arrives or reservations, commits and measurements race
    Then the request is refused, the delayed result cannot restore capacity, nothing is counted twice after a later reading, a commit cannot exceed its reservation, peak footprints respect ceilings, failures release only reclaimed bytes, unknown state fails closed and health reports what admission uses

  @status:implemented @spec:A22 @spec:A104 @spec:§11.5.1 @adr:0020 @test:tests.test_store_compat.BehaviouralTests.test_ordinary_usb_imports_create_no_permanent_library_copy_and_never_touch_the_store @test:tests.test_store_compat.BehaviouralTests.test_creating_the_store_changes_no_cache_generation_and_the_cache_stays_independently_recoverable @test:tests.test_store_retention.RetentionTests.test_retained_content_is_never_removed_by_age_inactivity_or_absence_from_a_setlist
  Scenario: Transient imported USB cache content is appliance-managed and a retained imported song is operator-managed
    Given an ordinary USB import and an imported song the operator explicitly retained in the musical library
    When storage pressure rises and the appliance cleans up
    Then the cache generations follow the unchanged ADR 0007 retention and limits and create no library copy, and the retained song is never removed for disuse or age
    # Leaving the library only through an explicit operator-approved storage action is V4.3

  @status:implemented @spec:A104 @spec:§11.5.2 @adr:0020 @test:tests.test_storage_accounting.ThresholdsAreHealthNotAdmissionTests.test_critical_utilisation_alone_does_not_refuse_an_admissible_request @test:tests.test_storage_accounting.ThresholdsAreHealthNotAdmissionTests.test_a_request_is_refused_below_the_low_threshold_when_it_would_breach_the_reserve
  Scenario: The health thresholds are not write-admission thresholds
    Given a filesystem at 96 percent used with the protected reserve intact and one at 60 percent where a request would breach the reserve
    When the indicator is read and new work is requested
    Then the first is CRITICAL but a request that fits the reserve is still admitted, the second is NORMAL but the oversized request is refused, and the reserve restricts unsafe writes immediately

  @status:implemented @spec:A20 @spec:A21 @spec:A22 @spec:§11.5.6 @adr:0036 @test:tests.test_store_retention.RetentionTests.test_the_roots_are_derived_not_stored_and_name_every_holder @test:tests.test_store_retention.RetentionTests.test_a_song_outside_every_setlist_survives_housekeeping @test:tests.test_store_retention.RetentionTests.test_an_inactive_revision_keeps_its_assets_after_the_song_moves_on @test:tests.test_store_retention.RetentionTests.test_a_shared_object_stays_while_any_valid_root_references_it @test:tests.test_store_retention.RetentionTests.test_a_pending_transaction_protects_its_dependencies_while_it_runs @test:tests.test_store_retention.RetentionTests.test_collection_stops_when_any_root_cannot_be_understood @test:tests.test_store_retention.RetentionTests.test_concurrent_operations_never_lose_or_expose_partial_state @test:tests.test_store_library.DurableLibraryTests.test_reserved_future_retention_roots_are_protected_without_any_behaviour @test:tests.test_store_publication.PublicationTests.test_publication_does_not_activate_and_changes_no_selection @test:tests.test_store_publication.PublicationTests.test_an_inactive_published_build_stays_available_and_protected_after_other_publications
  Scenario: Retention derives from every retention root and not from the active and previous pointers
    Given retained songs outside any setlist, an inactive published revision and reserved retention roots for captures and editable material
    When the active build changes, publication happens and recovery and collection run
    Then publishing does not activate, nothing retained is reclaimed, a reference that cannot be understood stops collection, and the reserved roots are protected without any creative behaviour
    # Software rollback never deletes committed data: tests.test_store_library.UnsupportedFormatTests

  # ---- V4.1 second review remediation (PR 27: F02a to F02c) ----

  @status:implemented @spec:A22 @spec:A104 @spec:§11.5.5 @adr:0020 @test:tests.test_storage_accounting_bound.UnobservedNeverForgottenTests.test_the_reviewed_300_operation_reproduction @test:tests.test_storage_accounting_bound.UnobservedNeverForgottenTests.test_the_accounting_stays_bounded_without_losing_a_byte @test:tests.test_storage_accounting_bound.UnobservedNeverForgottenTests.test_many_operations_across_categories @test:tests.test_storage_accounting_bound.UnobservedNeverForgottenTests.test_interleaved_commits_and_failures_with_residue @test:tests.test_storage_accounting_bound.UnobservedNeverForgottenTests.test_a_reading_that_predates_a_write_cannot_erase_it_even_at_the_bound @test:tests.test_storage_accounting_bound.UnobservedNeverForgottenTests.test_a_scan_that_predates_a_write_cannot_erase_it_even_at_the_bound @test:tests.test_storage_accounting_bound.UnobservedNeverForgottenTests.test_reconciliation_restores_capacity_exactly_once @test:tests.test_storage_accounting_bound.UnobservedNeverForgottenTests.test_a_reading_alone_does_not_release_what_a_scan_has_not_yet_shown @test:tests.test_storage_accounting_bound.UnobservedNeverForgottenTests.test_a_failed_measurement_does_not_expand_admission @test:tests.test_storage_accounting_bound.UnobservedNeverForgottenTests.test_concurrent_reservations_and_commits_at_the_accounting_bound
  Scenario: Unobserved consumption is never forgotten to keep a structure bounded
    Given a 1000 byte filesystem with a 100 byte reserve and 300 committed 3 byte writes with no new reading
    When new work is requested, readings and scans are delayed, fail or arrive, and reservations and commits race at the bound
    Then the reserve holds, no accounting record is evicted, a reading or scan that predates a write cannot erase it, a failed measurement never expands admission, and one later reading and scan restore exactly the reconciled capacity without double counting

  @status:implemented @spec:A22 @spec:§11.5.5 @adr:0020 @test:tests.test_storage_accounting_bound.RecheckIsNotExpansionTests.test_recheck_cannot_exceed_the_admitted_footprint @test:tests.test_storage_accounting_bound.RecheckIsNotExpansionTests.test_within_and_at_the_exact_authorised_boundary @test:tests.test_storage_accounting_bound.RecheckIsNotExpansionTests.test_after_a_successful_expansion_the_new_boundary_applies @test:tests.test_storage_accounting_bound.RecheckIsNotExpansionTests.test_after_a_refused_expansion_the_old_boundary_stays @test:tests.test_storage_accounting_bound.RecheckIsNotExpansionTests.test_expansion_refused_by_a_category_ceiling_or_the_global_reserve @test:tests.test_storage_accounting_bound.RecheckIsNotExpansionTests.test_recheck_respects_a_ceiling_that_others_have_since_consumed @test:tests.test_storage_accounting_bound.RecheckIsNotExpansionTests.test_after_release_or_commit_the_token_is_unknown @test:tests.test_storage_accounting_bound.RecheckIsNotExpansionTests.test_after_external_growth_and_unknown_state
  Scenario: Recheck validates admitted work and never expands a reservation
    Given a reservation of 10 bytes
    When recheck asks for 200 bytes, for the exact boundary, after a successful or refused expansion, after release, or after external growth
    Then only what admission or expansion granted passes, with stable refusal reasons for the ceiling, the reserve and an unknown reservation

  @status:implemented @spec:A21 @spec:A22 @spec:§11.5.5 @adr:0020 @test:tests.test_storage_accounting_bound.FailureResidueTests.test_residue_larger_than_the_reservation_is_accounted_in_full_and_reported @test:tests.test_storage_accounting_bound.FailureResidueTests.test_residue_equal_to_and_smaller_than_the_reservation @test:tests.test_storage_accounting_bound.FailureResidueTests.test_unknown_or_invalid_residue_is_accounted_as_the_whole_admitted_footprint @test:tests.test_storage_accounting_bound.FailureResidueTests.test_residue_after_cancellation_and_confirmed_cleanup @test:tests.test_storage_accounting_bound.FailureResidueTests.test_out_of_budget_residue_is_reconciled_by_a_later_reading_and_scan @test:tests.test_storage_accounting_bound.FailureResidueTests.test_a_commit_beyond_the_staging_category_allocation_is_refused_and_still_accounted @test:tests.test_storage_accounting_bound.FailureResidueTests.test_a_commit_beyond_the_final_category_allocation_is_refused_and_still_accounted @test:tests.test_storage_accounting_bound.FailureResidueTests.test_unused_reservation_in_one_category_does_not_authorise_another @test:tests.test_storage_accounting_bound.FailureResidueTests.test_an_explicit_expansion_authorises_the_larger_footprint_and_a_refused_one_changes_nothing @test:tests.test_storage_accounting_bound.FailureResidueTests.test_repeated_releases_and_commits_are_refused_without_double_accounting
  Scenario: Bytes that exist are accounted even when they exceed what was authorised
    Given an operation that fails or commits leaving more bytes than it reserved, or more in one category than allocated
    When the ledger is told what is physically on disk
    Then the report is refused as a violation but accounted in full, admission is restricted until a later reading and scan reconcile it, an invalid report is accounted as the whole footprint, confirmed cleanup returns the bytes only after measurement and repeated reports are refused

  # ---- V4.2 (durable asset persistence, publication, activation and recovery; ADR 0036 and 0020 Accepted) ----

  @status:implemented @spec:A20 @spec:A21 @spec:§11.5.5 @adr:0020 @test:tests.test_storage_recheck_unresolved.RecheckWhileUnresolvedTests.test_the_gap_a_fresh_reading_alone_authorised_continued_writing @test:tests.test_storage_recheck_unresolved.RecheckWhileUnresolvedTests.test_a_reading_without_a_scan_is_not_reconciliation_and_neither_is_a_scan_without_a_reading @test:tests.test_storage_recheck_unresolved.RecheckWhileUnresolvedTests.test_both_a_later_reading_and_a_later_scan_reconcile_and_work_resumes @test:tests.test_storage_recheck_unresolved.CrossCategoryResidueTests.test_an_unsplit_residue_across_two_categories_is_reconciled_before_further_writes @test:tests.test_store_admission.UnresolvedAccountingTests.test_unresolved_residue_stops_an_admitted_write_until_authoritatively_reconciled @test:tests.test_store_admission.UnresolvedAccountingTests.test_a_failed_operation_accounts_the_residue_it_left_in_each_category
  Scenario: An admitted writer stops while category accounting is unresolved
    Given a writer already admitted and another operation that reports physical residue beyond what it was admitted for
    When the writer re-judges its remaining work, even against a fresh filesystem reading
    Then it is refused with the same reconciliation requirement as new admission and nothing is committed
    And residue of different categories is accounted where it is or reconciled first, and work resumes only after a reading and a usage scan that began after the residue
    # Refusing storage work never interrupts existing playback

  @status:implemented @spec:A22 @adr:0020 @adr:0036 @test:tests.test_store_recovery.BoundedResidueTests.test_repeated_failures_and_recoveries_leave_no_unbounded_technical_residue @test:tests.test_store_recovery.FailedCleanupTests.test_a_failed_cleanup_is_reported_not_hidden_and_repeated_recovery_finishes_it
  Scenario: Repeated failed operations and recoveries leave no unbounded technical residue
    Given many injected write failures and repeated recoveries
    When the store is inspected
    Then no staging or intent remains, the ledger holds no reservation, unobserved consumption stays bounded and accounted usage equals the filesystem
    And residue that could not be removed stays accounted and reported until a later recovery removes it

  @status:implemented @spec:A20 @spec:A21 @adr:0036 @test:tests.test_store_library.StoreOwnershipTests.test_an_unrelated_directory_is_never_adopted @test:tests.test_store_library.UnsupportedFormatTests.test_a_newer_catalog_is_preserved_byte_for_byte_and_refused_safely @test:tests.test_store_library.UnsupportedFormatTests.test_a_newer_marker_is_refused_and_untouched @test:tests.test_store_library.UnsupportedFormatTests.test_malformed_metadata_is_corrupt_and_never_recreated @test:tests.test_store_recovery.CorruptionTests.test_a_corrupt_catalog_is_never_recreated @test:tests.test_store_compat.BehaviouralTests.test_a_newer_unsupported_store_does_not_obstruct_the_usb_only_workflow
  Scenario: A damaged or newer store is preserved, refused safely and never blocks the USB-only workflow
    Given a directory Cue does not manage, a store of a newer format and a store whose catalog is corrupt
    When each is opened
    Then none is adopted, deleted, rewritten or recreated, V2 operations refuse with a diagnostic and the USB-only import and playback workflow is unaffected

  @status:implemented @spec:A20 @spec:A21 @adr:0036 @adr:0017 @test:tests.test_store_library.DurableLibraryTests.test_songs_setlists_order_and_repeated_references_survive_restart @test:tests.test_store_library.DurableLibraryTests.test_renaming_and_reordering_change_no_identity_and_no_content @test:tests.test_store_assets.AssetWriteTests.test_identical_content_under_two_identities_is_stored_once_and_identities_stay_distinct @test:tests.test_store_library.DurableLibraryTests.test_invalid_domain_changes_are_rejected_and_nothing_is_committed
  Scenario: The retained library survives restart with stable opaque identities
    Given retained songs, a setlist that references one song twice, and two songs whose audio is identical
    When a song is renamed, the setlist is reordered and the appliance restarts
    Then identities, ordering and repeated references are unchanged, identical audio is stored once, distinct songs stay distinct and invalid changes are rejected without effect

  # ---- V4.2 remediation (PR 28 independent review, findings F01 to F06) ----

  @status:implemented @requires-hardware @spec:A21 @spec:A22 @adr:0020 @adr:0036 @test:tests.test_store_commit_outcome.AfterDurableCommitCleanupTests.test_a_failing_ledger_settlement_never_turns_a_durable_commit_into_a_failure @test:tests.test_store_commit_outcome.AfterDurableCommitCleanupTests.test_a_settlement_the_ledger_refuses_is_surfaced_until_reconciled @test:tests.test_store_commit_outcome.AfterDurableCommitCleanupTests.test_failure_clearing_the_intent_is_reported_accounted_and_retried_by_recovery @test:tests.test_store_commit_outcome.AfterDurableCommitCleanupTests.test_failure_removing_staging_leaves_accounted_residue_that_recovery_removes @test:tests.test_store_commit_outcome.AfterTheRenameTests.test_a_failure_after_the_directory_sync_is_a_confirmed_durable_commit @test:tests.test_store_commit_outcome.AfterTheRenameTests.test_eio_immediately_after_the_rename @test:tests.test_store_commit_outcome.AfterTheRenameTests.test_every_filesystem_error_kind_at_the_directory_sync_is_uncertain_never_a_clean_failure @test:tests.test_store_commit_outcome.AfterTheRenameTests.test_reconcile_stays_unconfirmed_and_deletes_nothing_while_the_sync_keeps_failing @test:tests.test_store_commit_outcome.AfterTheRenameTests.test_recovery_while_unreconciled_cleans_nothing @test:tests.test_store_commit_outcome.AfterTheRenameTests.test_reopening_after_an_uncertain_commit_recovers_it_exactly_once_and_repeated_recovery_is_safe @test:tests.test_store_commit_outcome.BeforeTheRenameTests.test_file_sync_write_and_temp_failures_commit_nothing @test:tests.test_store_commit_outcome.InitialisationOutcomeTests.test_a_failure_after_an_initial_file_rename_is_resumable_and_never_destructive
  Scenario: A failure after the commit point never undoes, hides or double-reports a commit
    Given a failure injected at each file sync, rename, directory sync, intent removal, staging removal and ledger settlement of library retention, build publication, activation, rollback and initialisation
    When the failure is EIO, ENOSPC, EROFS or a quota error
    Then a failure before the rename commits nothing and cleans only its own residue, and a failure after the rename but before confirmed durability is reported as an uncertain commit stating what is visible
    And an uncertain commit deletes nothing, keeps its intent as evidence, refuses further writes until reconciled, accounts the whole footprint conservatively and recovers exactly once on reopen
    And a failure after confirmed durability is a success with visible, accounted, retryable residue
    # Injected exceptions and killed processes are software evidence; power loss on the OptiPlex SSD (A21, A22) is NOT RUN

  @status:implemented @spec:A20 @spec:A21 @adr:0020 @adr:0036 @test:tests.test_store_recovery_order.CleanupFailureTests.test_a_failed_cleanup_never_claims_freed_bytes_stays_accounted_and_is_retried @test:tests.test_store_recovery_order.CleanupFailureTests.test_safe_residue_is_cleaned_while_uncertain_musical_artifacts_are_preserved_and_reported_exactly @test:tests.test_store_recovery_order.DanglingSelectionTests.test_a_dangling_previous_selection_deletes_nothing @test:tests.test_store_recovery_order.DanglingSelectionTests.test_an_active_selection_naming_an_unlisted_manifest_deletes_nothing @test:tests.test_store_recovery_order.DanglingSelectionTests.test_recovery_resumes_when_the_dangling_root_is_repaired @test:tests.test_store_recovery_order.InterruptedPublicationTests.test_an_abandoned_publication_is_cleaned_only_when_the_roots_are_understood @test:tests.test_store_recovery_order.InterruptedPublicationTests.test_with_a_corrupt_selection_the_interrupted_publication_is_kept_as_evidence_then_resumed @test:tests.test_store_recovery_order.UnderstandingTests.test_a_corrupt_build_manifest_blocks_collection @test:tests.test_store_recovery_order.UnderstandingTests.test_a_missing_retained_object_protects_an_orphan_object_but_not_staging @test:tests.test_store_recovery_order.UnderstandingTests.test_a_stray_manifest_nobody_accounts_for_is_reported_and_kept @test:tests.test_store_recovery_order.UnderstandingTests.test_a_valid_orphan_is_collected_when_every_root_is_understood @test:tests.test_store_recovery_order.UnderstandingTests.test_an_unknown_retention_root_type_is_unsupported_and_untouched @test:tests.test_store_recovery_order.UnderstandingTests.test_an_unreadable_intent_is_kept_and_blocks_all_cleanup
  Scenario: Recovery understands every retention root before it deletes anything @test:tests.test_store_recovery_order.UnderstandingTests.test_an_intent_of_an_unsupported_format_is_kept_untouched_and_blocks_cleanup
    Given a dangling active or previous selection, a missing or damaged retained object, an unreadable intent, a corrupt build manifest, an unsupported root type, or an interrupted publication with a corrupt selection
    When the store is opened and recovered, repeatedly
    Then nothing meaningful is deleted and no transaction evidence is erased while a root is not understood, only proven abandoned residue is cleaned, and the report states exactly what was cleaned, preserved and refused
    And a failed cleanup stays visible, accounted and retryable and never claims freed bytes

  @status:implemented @spec:A21 @spec:A22 @spec:§11.5.5 @adr:0020 @test:tests.test_store_admission_peak.BoundTests.test_a_stream_longer_than_its_declared_size_stops_before_writing_beyond_the_bound @test:tests.test_store_admission_peak.DeduplicationTests.test_a_repair_with_room_replaces_the_object_and_the_ledger_agrees_with_the_filesystem @test:tests.test_store_admission_peak.DeduplicationTests.test_a_retained_large_asset_submitted_again_with_its_digest_writes_nothing_even_when_space_is_tight @test:tests.test_store_admission_peak.DeduplicationTests.test_an_unknown_large_asset_is_refused_before_a_single_byte_is_staged_when_space_is_short @test:tests.test_store_admission_peak.DeduplicationTests.test_deduplication_needs_no_temporary_capacity @test:tests.test_store_admission_peak.DeduplicationTests.test_duplicates_without_a_declared_digest_are_charged_in_full_then_settled_to_the_truth @test:tests.test_store_admission_peak.DeduplicationTests.test_repairing_a_damaged_object_charges_the_staged_copy_as_temporary @test:tests.test_store_admission_peak.DeduplicationTests.test_several_duplicates_in_one_transaction_are_staged_once @test:tests.test_store_admission_peak.DeduplicationTests.test_staging_capacity_is_judged_separately_from_final_capacity @test:tests.test_store_admission_peak.RecheckTests.test_a_catalog_that_outgrows_its_estimate_needs_an_explicit_expansion_which_can_be_refused @test:tests.test_store_admission_peak.RecheckTests.test_external_growth_immediately_before_the_final_catalog_write_stops_it_and_cleans_precommit_residue @test:tests.test_store_admission_peak.RecheckTests.test_external_growth_immediately_before_the_first_write_stops_the_operation_with_nothing_written @test:tests.test_store_admission_peak.RecheckTests.test_unresolved_accounting_stops_an_already_admitted_operation_before_its_final_write @test:tests.test_store_admission_peak.ResidueTests.test_residue_that_survives_a_failed_cleanup_stays_accounted_and_is_never_reported_freed
  Scenario: Peak storage admission covers staging, replacement and metadata and no write exceeds its admitted footprint
    Given retained and new assets, duplicates inside and across transactions, a damaged retained object to repair, a stream longer than declared, and external growth before a write
    When retention is requested under tight free space, a temporary ceiling, a growing catalog or unresolved accounting
    Then deduplication either avoids the write or is charged for it, final retained, temporary and replacement bytes are judged separately against the category ceilings and the reserve, and growth needs an explicit expansion
    And the operation stops before writing beyond its authorisation, ledger settlement is inspected, and the accounting equals the filesystem after reconciliation
    # Cue's own writers do not knowingly exceed their authorisation; an unrelated process filling the disk is detected and stopped, not prevented

  @status:implemented @spec:A20 @spec:A23 @adr:0020 @adr:0036 @test:tests.test_store_transitions.LegitimateEditTests.test_adding_creating_renaming_editing_and_reordering_all_work @test:tests.test_store_transitions.RefusedTransitionTests.test_a_destructive_change_hidden_inside_an_otherwise_valid_edit_rejects_the_whole_edit @test:tests.test_store_transitions.RefusedTransitionTests.test_a_draft_cannot_be_silently_discarded_but_may_become_a_published_revision @test:tests.test_store_transitions.RefusedTransitionTests.test_a_pin_cannot_be_released_unless_something_else_still_retains_the_content @test:tests.test_store_transitions.RefusedTransitionTests.test_a_published_revision_cannot_be_removed @test:tests.test_store_transitions.RefusedTransitionTests.test_a_published_revision_cannot_be_rewritten @test:tests.test_store_transitions.RefusedTransitionTests.test_a_setlist_a_published_build_was_made_from_cannot_vanish @test:tests.test_store_transitions.RefusedTransitionTests.test_a_song_that_is_in_no_setlist_cannot_be_removed @test:tests.test_store_transitions.RefusedTransitionTests.test_an_editing_callback_cannot_remove_a_retained_asset @test:tests.test_store_transitions.RefusedTransitionTests.test_content_cannot_be_replaced_under_an_existing_asset_identity @test:tests.test_store_transitions.RefusedTransitionTests.test_published_builds_are_untouched_by_any_library_edit @test:tests.test_store_transitions.RefusedTransitionTests.test_removing_a_song_from_a_setlist_never_authorises_deleting_it_or_its_audio @test:tests.test_store_transitions.RootReleaseTests.test_releasing_the_last_root_of_a_content_identity_is_refused
  Scenario: An ordinary library edit cannot remove or rewrite retained musical material @test:tests.test_store_transitions.WriteReadConsistencyTests.test_a_catalog_the_store_would_refuse_to_read_back_is_never_committed @test:tests.test_store_transitions.WriteReadConsistencyTests.test_a_build_manifest_the_store_would_refuse_is_never_published
    Given retained assets, songs, published revisions, drafts, setlists, pins and published builds
    When an editing callback tries to remove or replace them, discard a draft, release the last retention root of content, or hide such a change inside a valid edit
    Then the whole edit is refused before anything is written, the committed state is byte-identical, and legitimate additions, renames, draft edits, new revisions, reordering and non-destructive pin and root changes still work
    # No bypass flag exists: explicit, operator-authorised removal and archival are V4.3

  @status:implemented @spec:A104 @spec:A105 @spec:§11.5.6 @adr:0020 @adr:0036 @test:tests.test_store_inventory_roots.DegradedRetentionTests.test_an_unreconciled_commit_is_not_an_understood_retention_graph @test:tests.test_store_inventory_roots.DegradedRetentionTests.test_unreadable_retention_metadata_exposes_the_limitation_instead_of_an_estimate @test:tests.test_store_inventory_roots.InactiveBuildRetentionTests.test_a_song_kept_only_by_an_inactive_published_build_is_not_archivable_and_reclaims_nothing @test:tests.test_store_inventory_roots.InactiveBuildRetentionTests.test_active_and_previous_keep_their_distinct_roles @test:tests.test_store_inventory_roots.InactiveBuildRetentionTests.test_several_inactive_builds_sharing_an_asset_count_it_once @test:tests.test_store_inventory_roots.InactiveBuildRetentionTests.test_the_management_views_agree_with_physical_collection @test:tests.test_store_inventory_roots.NonEntityRootTests.test_a_pending_transaction_keeps_the_content_it_names @test:tests.test_store_inventory_roots.NonEntityRootTests.test_a_reserved_extension_root_keeps_shared_content_reclaimable_at_zero @test:tests.test_store_inventory_roots.NonEntityRootTests.test_a_song_outside_every_root_is_the_baseline_reclaimable_case @test:tests.test_store_inventory_roots.NonEntityRootTests.test_a_standalone_pin_keeps_the_content @test:tests.test_store_inventory_roots.NonEntityRootTests.test_content_shared_with_a_protected_song_is_never_reclaimable_through_an_eligible_one @test:tests.test_store_inventory_roots.PrivacyAndBoundsTests.test_inspection_reads_only_memory @test:tests.test_store_inventory_roots.PrivacyAndBoundsTests.test_operator_views_expose_no_paths_digests_or_store_identity @test:tests.test_store_inventory_roots.SharedCategoryTests.test_store_staging_is_temporary_and_never_cache_staging_and_nothing_is_counted_twice
  Scenario: Storage management and physical collection use one retention graph
    Given a song kept only by an inactive published build, content shared by several builds, and content kept by a pin, a reserved extension root or a pending transaction
    When the management inventory, the reclamation review and the collector evaluate retention
    Then protected and reclaimable figures agree with what collection would keep, shared content is counted once as physical bytes, and store staging is never attributed to the cache
    And when retention cannot be understood nothing is offered as reclaimable and the limitation is exposed, read-only, from memory, without paths or identities

  @status:implemented @spec:A20 @spec:A21 @adr:0020 @adr:0036 @test:tests.test_store_readiness.DamageAfterReopenTests.test_a_corrupt_manifest_is_damaged @test:tests.test_store_readiness.DamageAfterReopenTests.test_a_missing_asset_of_the_active_build_is_supported_in_format_but_never_ready @test:tests.test_store_readiness.DamageAfterReopenTests.test_a_resized_asset_is_damaged @test:tests.test_store_readiness.DamageAfterReopenTests.test_a_same_size_corrupted_asset_is_unverified_until_preparation_finds_it @test:tests.test_store_readiness.IsolationTests.test_one_damaged_build_does_not_invalidate_an_unrelated_valid_one @test:tests.test_store_readiness.PreparationBoundaryTests.test_a_repaired_closure_is_ready_again_only_after_verification @test:tests.test_store_readiness.PreparationBoundaryTests.test_a_successful_activation_is_not_proof_after_a_restart @test:tests.test_store_readiness.PreparationBoundaryTests.test_a_valid_but_unprepared_build_is_not_ready @test:tests.test_store_readiness.PreparationBoundaryTests.test_later_detected_corruption_invalidates_readiness @test:tests.test_store_readiness.PreparationBoundaryTests.test_preparation_restores_readiness_and_a_plan_reads_memory_only @test:tests.test_store_readiness.UnsupportedFormatTests.test_unsupported_cue_forms_stay_unsupported_even_when_prepared_and_intact @test:tests.test_store_readiness.V1PlaybackUnaffectedTests.test_no_runtime_module_depends_on_the_store_or_its_readiness
  Scenario: Playback support, integrity, preparation and availability are separate facts
    Given an activated build whose asset is later missing, resized, silently corrupted or whose manifest is corrupt, and a valid build never prepared
    When the store is reopened and a playback plan is requested
    Then a build the engine could represent but whose closure is damaged or unverified yields no usable plan, a restart is not proof of readiness, preparation re-verifies and restores readiness, one damaged build leaves unrelated builds ready, and unsupported cue forms stay unsupported
    And the plan itself reads memory only, so no hashing or scanning can reach a playback path

  @status:implemented @spec:A21 @spec:A22 @adr:0020 @adr:0036 @requires-hardware @test:tests.test_store_postcommit.PostCommitFailureTests.test_cleanup_failures_are_reported_as_housekeeping_not_as_an_uncommitted_operation @test:tests.test_store_postcommit.PostCommitFailureTests.test_consecutive_failures_across_two_operations_still_never_lose_content @test:tests.test_store_postcommit.PostCommitFailureTests.test_every_compound_failure_leaves_the_commit_intact_reported_as_success_and_recoverable @test:tests.test_store_postcommit.PostCommitFailureTests.test_the_reviewed_two_failure_scenario_publication_staging_removal_then_measurement @test:tests.test_store_postcommit.PostCommitFailureTests.test_unmeasurable_residue_is_accounted_conservatively_never_as_zero
  Scenario: A confirmed commit cannot be undone by post-commit housekeeping, measurement, settlement or diagnostic failures
    Given a durably committed library change, publication, activation or rollback
    When cleanup, residue measurement, intent removal, ledger settlement, reconciliation and snapshot publication fail, singly and in combination
    Then the operation reports success, every committed object, manifest and selection is intact, unmeasurable residue stays conservatively accounted, and recovery completes once the filesystem is healthy
    # structural: the transaction try-block ends at the commit point; post-commit housekeeping is total and runs outside every pre-commit handler. Software evidence only; A21 and A22 NOT RUN

  @status:implemented @spec:A21 @spec:A22 @adr:0020 @adr:0036 @requires-hardware @test:tests.test_store_postcommit.RestartTests.test_a_healthy_restart_after_an_uncertain_commit_recovers_it_exactly_once @test:tests.test_store_postcommit.RestartTests.test_a_proven_uncommitted_transaction_does_not_need_synchronisation @test:tests.test_store_postcommit.RestartTests.test_a_restart_while_synchronisation_keeps_failing_preserves_the_uncertainty @test:tests.test_store_postcommit.RestartTests.test_once_synchronisation_succeeds_reconciliation_completes_and_is_idempotent
  Scenario: An uncertain commit stays uncertain across a service restart or process death until durability is confirmed
    Given a commit whose rename happened but whose durability was not confirmed, then a restart while synchronisation still fails
    When the store is reopened, reconciled while synchronisation fails, and reconciled again once it succeeds
    Then the reopened store reports the commit unreconciled from the evidence alone, keeps the intent, deletes nothing, refuses writes, and completes reconciliation idempotently only after synchronisation succeeds
    # a visible catalog or selection is not proof of durability; not power-loss evidence. A21 and A22 NOT RUN

  @status:implemented @spec:A104 @spec:A105 @adr:0020 @adr:0036 @test:tests.test_store_recovery_order.UnexplainedManifestTests.test_an_older_catalog_beside_a_newer_inactive_manifest_keeps_its_unique_audio @test:tests.test_store_recovery_order.UnexplainedManifestTests.test_an_ordinary_stray_file_is_reported_but_does_not_block_collection @test:tests.test_store_recovery_order.UnexplainedManifestTests.test_an_unreadable_or_unsupported_unexplained_manifest_blocks_collection_too @test:tests.test_store_recovery_order.UnexplainedManifestTests.test_collection_resumes_only_when_the_discrepancy_is_explicitly_resolved @test:tests.test_store_recovery_order.UnexplainedManifestTests.test_removing_the_unexplained_manifest_by_hand_lets_the_orphan_object_be_collected @test:tests.test_store_recovery_order.UnexplainedManifestTests.test_several_unexplained_manifests_sharing_content_all_protect_it
  Scenario: An unexplained published manifest is retention uncertainty and protects the content it may name
    Given an older catalog beside a newer manifest and its unique audio, and unreadable, unsupported and duplicate unexplained manifests
    When the store is recovered and the retention graph is inspected
    Then no object is collected, nothing is adopted, activated or rewritten, proven technical residue is still removed, the operator view and the collector agree that retention is not understood, and collection resumes only once the discrepancy is resolved by the operator
    # an ordinary stray file is not a musical retention root

  @status:implemented @spec:A21 @spec:A22 @adr:0020 @adr:0036 @test:tests.test_store_admission_peak.RepairAdmissionTests.test_a_missing_object_cannot_be_recreated_beyond_the_category_ceiling @test:tests.test_store_admission_peak.RepairAdmissionTests.test_a_missing_object_is_repaired_within_both_category_and_global_limits_and_reconciles_exactly @test:tests.test_store_admission_peak.RepairAdmissionTests.test_a_same_size_corrupt_object_needs_staging_but_no_final_growth @test:tests.test_store_admission_peak.RepairAdmissionTests.test_a_sparse_object_is_charged_by_its_physical_allocation_not_its_logical_size @test:tests.test_store_admission_peak.RepairAdmissionTests.test_a_tight_recorded_category_refuses_even_when_the_incoming_category_is_roomy @test:tests.test_store_admission_peak.RepairAdmissionTests.test_a_truncated_object_is_charged_for_the_growth_it_actually_needs @test:tests.test_store_admission_peak.RepairAdmissionTests.test_allocation_figures_come_from_the_filesystem_not_from_assumptions @test:tests.test_store_admission_peak.RepairAdmissionTests.test_sufficient_final_capacity_but_insufficient_staging_capacity_is_refused @test:tests.test_store_admission_peak.RepairAdmissionTests.test_the_hash_only_deduplication_of_an_intact_object_is_unchanged @test:tests.test_store_admission_peak.RepairAdmissionTests.test_the_repair_is_charged_to_the_category_the_object_is_recorded_in
  Scenario: Repair admission is judged against measured physical allocation and the recorded category
    Given a retained object that is missing, truncated, sparse or same-size corrupt, with tight category and staging ceilings
    When its expected digest is submitted again
    Then the repair is refused before any write unless the actual growth fits the recorded category, the staging fits the temporary ceiling and the reserve, while intact deduplication still writes nothing
    # allocation is measured from the filesystem, never assumed from the logical size

  @status:implemented @spec:A20 @spec:A21 @adr:0020 @adr:0036 @test:tests.test_store_readiness.SharedContentTests.test_a_damaged_manifest_unique_to_one_build_does_not_touch_the_others @test:tests.test_store_readiness.SharedContentTests.test_a_repair_does_not_restore_historical_preparation @test:tests.test_store_readiness.SharedContentTests.test_after_a_restart_nothing_is_ready_and_known_damage_is_found_again @test:tests.test_store_readiness.SharedContentTests.test_damage_found_by_explicit_verify_invalidates_every_dependent @test:tests.test_store_readiness.SharedContentTests.test_damage_found_during_activation_invalidates_the_other_prepared_builds @test:tests.test_store_readiness.SharedContentTests.test_damage_found_during_rollback_verification_invalidates_dependents @test:tests.test_store_readiness.SharedContentTests.test_damage_to_one_of_several_shared_dependencies_is_enough @test:tests.test_store_readiness.SharedContentTests.test_same_size_corruption_found_through_one_build_invalidates_every_dependent_build @test:tests.test_store_readiness.SharedContentTests.test_shared_missing_audio_invalidates_all_dependents_after_verify
  Scenario: Damage to shared content invalidates every dependent build and repair does not restore preparation
    Given several prepared builds sharing audio, and one unrelated build
    When damage is found by preparation, activation, rollback or explicit verification, and later repaired
    Then every dependent build is damaged and refused, unrelated builds stay ready, and only a fresh preparation makes an affected build ready again
    # the plan still reads memory only: no I/O on a playback path

  @status:implemented @spec:A20 @spec:A21 @adr:0020 @adr:0036 @test:tests.test_store_readiness.UncertainSelectionTests.test_a_healthy_durably_selected_build_is_ready_in_ordinary_conditions @test:tests.test_store_readiness.UncertainSelectionTests.test_a_valid_prepared_candidate_that_is_not_the_confirmed_selection_stays_inspectable @test:tests.test_store_readiness.UncertainSelectionTests.test_an_uncertain_activation_is_not_performance_ready @test:tests.test_store_readiness.UncertainSelectionTests.test_an_uncertain_rollback_is_not_performance_ready @test:tests.test_store_readiness.UncertainSelectionTests.test_the_restriction_survives_a_restart_and_ends_only_with_reconciliation
  Scenario: An unconfirmed selection is not performance ready
    Given an activation or rollback whose durability is not confirmed, in this process or after a restart
    When a playback plan is requested for the selected or the named active build
    Then it is refused as unreconciled with a stable reason, no alternative is chosen, a non-selected build stays inspectable, and readiness returns only after reconciliation
    # audio is never started automatically

  @status:implemented @spec:A21 @spec:A22 @adr:0020 @adr:0036 @requires-hardware @test:tests.test_store_final.MultipleIntentTests.test_an_unrelated_healthy_build_stays_inspectable @test:tests.test_store_final.MultipleIntentTests.test_enumeration_order_does_not_matter @test:tests.test_store_final.MultipleIntentTests.test_one_outstanding_catalog_intent_does_not_affect_playback @test:tests.test_store_final.MultipleIntentTests.test_one_outstanding_selection_intent @test:tests.test_store_final.MultipleIntentTests.test_repeated_restarts_and_failed_reconciliation_keep_every_restriction @test:tests.test_store_final.MultipleIntentTests.test_several_outstanding_catalog_intents_are_all_preserved_and_all_cleared_together @test:tests.test_store_final.MultipleIntentTests.test_several_outstanding_selection_intents @test:tests.test_store_final.MultipleIntentTests.test_successful_reconciliation_restores_readiness_and_clears_every_intent @test:tests.test_store_final.MultipleIntentTests.test_the_in_process_uncertainty_is_widened_by_leftover_evidence_at_recovery @test:tests.test_store_final.MultipleIntentTests.test_the_reviewed_scenario_a_library_intent_sorting_first_cannot_hide_selection_uncertainty
  Scenario: Recovery accounts for every unresolved transaction and an unconfirmed selection cannot be prepared into readiness
    Given several committed transactions whose intents remain, among them a library transaction and an unconfirmed activation or rollback, in either enumeration order
    When the store restarts while metadata synchronisation keeps failing, is prepared, reconciled and restarted again
    Then uncertainty is derived from all the evidence (catalog and selection kinds are independent and can coexist), the selected build is never playable by plan or by name while selection durability is unconfirmed, a successful integrity check does not override it, every intent is preserved and writes are refused, and reconciliation restores readiness once synchronisation succeeds
    # unrelated healthy builds stay inspectable by name; software evidence only, A21 and A22 NOT RUN

  @status:implemented @spec:A21 @spec:A22 @adr:0020 @adr:0036 @test:tests.test_store_final.DiscoveredIdentityTests.test_a_mixed_transaction_is_refused_whole_before_anything_is_published @test:tests.test_store_final.DiscoveredIdentityTests.test_a_mixed_transaction_succeeds_when_it_fits @test:tests.test_store_final.DiscoveredIdentityTests.test_a_same_size_corrupt_object_needs_no_final_growth_whatever_the_ceiling @test:tests.test_store_final.DiscoveredIdentityTests.test_a_sparse_object_is_measured_by_the_production_contract_and_so_needs_no_growth @test:tests.test_store_final.DiscoveredIdentityTests.test_every_kind_of_damage_is_charged_to_the_recorded_category_when_discovered @test:tests.test_store_final.DiscoveredIdentityTests.test_insufficient_filesystem_reserve_after_the_identity_is_discovered @test:tests.test_store_final.DiscoveredIdentityTests.test_intact_duplicate_content_costs_no_final_growth @test:tests.test_store_final.DiscoveredIdentityTests.test_matching_requested_and_recorded_categories @test:tests.test_store_final.DiscoveredIdentityTests.test_several_sources_discovering_the_same_digest_are_counted_once @test:tests.test_store_final.DiscoveredIdentityTests.test_success_when_every_limit_permits @test:tests.test_store_final.DiscoveredIdentityTests.test_the_reviewed_scenario_a_missing_object_submitted_blind_as_another_category_is_refused @test:tests.test_store_final.DiscoveredIdentityTests.test_with_and_without_a_declared_digest_the_outcome_is_the_same
  Scenario: Content whose identity is discovered while ingesting is admitted in the category that owns it
    Given a retained object that is missing, truncated or corrupt and bytes submitted without a declared digest under another category
    When the identity is discovered, the recorded category is resolved and the repair growth is admitted before publication
    Then a refusal leaves no final object published, the catalog and ledger unchanged and staging cleaned, success is charged to the recorded category, several sources of one digest count once, and a mixed transaction is judged whole
    # the caller can never reclassify retained content; sparse files follow the shared measure (logical size or allocation, whichever is larger)

  @status:implemented @spec:A20 @spec:A21 @adr:0020 @adr:0036 @test:tests.test_store_final.ObservationTests.test_a_cheaper_structural_inspection_cannot_hide_known_damage @test:tests.test_store_final.ObservationTests.test_a_refused_publication_that_finds_damage_invalidates_the_prepared_builds @test:tests.test_store_final.ObservationTests.test_a_refused_repair_that_finds_damage_invalidates_the_prepared_builds @test:tests.test_store_final.ObservationTests.test_a_refused_rollback_with_a_damaged_manifest_invalidates_that_build_only @test:tests.test_store_final.ObservationTests.test_an_unverifiable_object_is_not_reported_as_damaged @test:tests.test_store_final.ObservationTests.test_damage_found_by_a_failed_activation_still_counts_when_the_operation_failed_for_another_reason @test:tests.test_store_final.ObservationTests.test_known_damage_persists_through_a_restart_only_as_unverified_until_found_again @test:tests.test_store_final.ObservationTests.test_playback_plan_adds_no_filesystem_access @test:tests.test_store_final.ObservationTests.test_repair_never_restores_preparation_and_verification_alone_does_not_either
  Scenario: Every integrity observation invalidates every dependent prepared build whatever the discovering operation then does
    Given prepared builds sharing content, an unrelated build, and operations that refuse for admission, publication or rollback reasons
    When damage is discovered during publication, repair planning, rollback validation, recovery inspection or verification
    Then dependent builds stop being playable by plan and by name, a damaged manifest affects only its build, repair and verification alone do not restore preparation, an unverifiable object is reported as unverified and not as damaged, and the plan adds no filesystem access
    # preparation is re-established only by a fresh preparation or an authorised selection

  @status:implemented @spec:A20 @spec:A21 @adr:0020 @adr:0036 @test:tests.test_store_closure.ReservationLifecycleTests.test_the_reviewed_reproduction_no_index_error_no_leaked_reservation @test:tests.test_store_closure.ReservationLifecycleTests.test_multiple_initial_reservations @test:tests.test_store_closure.ReservationLifecycleTests.test_failure_after_one_additional_reservation_before_another @test:tests.test_store_closure.ReservationLifecycleTests.test_failure_after_an_expanded_reservation @test:tests.test_store_closure.ReservationLifecycleTests.test_one_failed_settlement_does_not_abandon_the_others_or_mask_the_error @test:tests.test_store_closure.ReservationLifecycleTests.test_consecutive_failures_in_one_running_store_accumulate_nothing @test:tests.test_store_closure.ReservationLifecycleTests.test_the_residue_list_shorter_than_the_reservations_is_conservative_not_an_error
  Scenario: Every reservation of a failed multi-category transaction reaches a terminal state
    Given a retained object whose file is missing, content submitted blind under another category, and a failure at any point after the extra reservation was acquired
    When the transaction fails
    Then the original error is reported, no reservation remains active, the repaired retained object stays protected and is accounted under its recorded category, a failing settlement cannot abandon the others, and a healthy reconciliation brings the ledger back to the filesystem
    # fault injection is software evidence only; power loss and ENOSPC on the appliance remain NOT RUN (A21, A22)

  @status:implemented @spec:A20 @spec:A21 @adr:0020 @adr:0036 @test:tests.test_store_closure.ObjectLayerObservationTests.test_the_reviewed_scenario_same_size_corruption_found_at_publication_with_a_failing_repair @test:tests.test_store_closure.ObjectLayerObservationTests.test_missing_retained_content_found_at_publication @test:tests.test_store_closure.ObjectLayerObservationTests.test_truncated_retained_content_found_at_publication @test:tests.test_store_closure.ObjectLayerObservationTests.test_unreadable_retained_content_is_unverified_not_damaged @test:tests.test_store_closure.ObjectLayerObservationTests.test_successful_replacement_does_not_restore_preparation_only_a_fresh_prepare_does @test:tests.test_store_closure.ObjectLayerObservationTests.test_failure_after_replacement_but_before_catalog_commit
  Scenario: Damage found by the object layer withdraws preparation before the repair is attempted
    Given prepared builds sharing a retained object that is corrupt, truncated, missing or unreadable, and content submitted without a declared digest
    When publication discovers the damage and the replacement fails, or succeeds, or the catalog commit then fails
    Then every dependent build stops being playable by plan and by name, an unrelated build is unaffected, unreadable content is unverified rather than damaged, and only a fresh preparation restores readiness

  @status:implemented @spec:A20 @spec:A21 @adr:0020 @adr:0036 @test:tests.test_store_closure.ReservationLifecycleTests.test_duplicate_retained_repair_then_failure_counts_the_growth_once_and_keeps_the_object @test:tests.test_store_closure.ReservationLifecycleTests.test_duplicates_with_declared_and_discovered_identities @test:tests.test_store_closure.ReservationLifecycleTests.test_duplicate_novel_content_then_failure_is_cleaned_up_once @test:tests.test_store_closure.ReservationLifecycleTests.test_a_successful_transaction_with_duplicate_content_counts_it_once @test:tests.test_store_closure.ObjectLayerObservationTests.test_an_unexpected_entry_in_place_of_a_retained_object_withdraws_preparation
  Scenario: Duplicate content keeps its original accounting state and an unexpected entry withdraws preparation
    Given content repeated within one transaction, and a directory or link standing where a retained object belongs
    When the transaction fails after publishing, or publication meets the unexpected entry
    Then retained growth is counted once and the category ceiling still holds, new unreferenced content is cleaned up, the entry is refused untouched, and every dependent build loses preparation

  # ---- Timing knowledge in the shared storage policy (ADR 0040, 0036, Accepted). Planned ---------------

  @status:planned @spec:A115 @adr:0041 @adr:0036
  Scenario: Published gains are pinned and immutable
    Given a published performance revision with pinned effective layer gains
    When an authored gain is later changed in a draft
    Then the published revision keeps its pinned gains and a new revision is needed to carry the change

  @status:planned @spec:A118 @adr:0040 @adr:0020
  Scenario: Timing observations and working timing data are bounded and refused rather than grown silently
    Given timing evidence at its configured bound
    When more evidence is committed
    Then it is condensed or refused with a reason and storage grows no further

  @status:implemented @spec:A118 @adr:0040 @adr:0036 @test:tests.test_store_timing_pin_retention.SurvivalTests.test_storage_pressure_collection_never_removes_a_pinned_document @test:tests.test_store_timing_pin_retention.RootTests.test_both_documents_are_named_roots_of_the_build_and_of_the_derived_graph
  Scenario: Housekeeping and storage pressure never remove approved timing profiles referenced by retained performances
    Given approved profile revisions referenced by retained and published revisions and unreferenced candidates
    When storage pressure triggers cleanup
    Then only explicitly disposable working data is considered and referenced approved profiles are preserved

  @status:planned @spec:A118 @adr:0040 @adr:0020
  Scenario: Timing retention is understandable per song and per profile and the storage thresholds are unchanged
    Given the logical storage view
    When timing knowledge is listed
    Then it is shown per song and per profile in musical terms, the 85 % and 95 % health thresholds and the reserve are unchanged and nothing approved is deleted automatically

  # ---- V4T timing persistence (PR 31; Accepted ADR 0043 decides the format, ADR 0040 is the Accepted contract) ----
  # ADR 0043 was Accepted on 2026-12-28 (architecture only). Every scenario below the T1 block is planned: none is implemented and none has a test. The T1 block (owner-authorised 2026-12-28) holds the
  # scenarios whose COMPLETE behaviour is the pure timing domain layer (cue/domain/timing.py, docs/TIMING-DOCUMENTS.md): no store, publication,
  # archive, restore, controller, audio or hardware is involved, and each says so. The broader A117 and A118 scenarios stay planned.

  # ---- V4T T1: pure timing domain documents and identities (implemented; nothing is persisted, published or played) ----

  @status:implemented @spec:A117 @adr:0043 @test:tests.test_timing_canonical_identity.CanonicalSerialisationTests.test_the_canonical_rules_on_a_tiny_value @test:tests.test_timing_canonical_identity.CanonicalSerialisationTests.test_documents_are_ascii_sorted_whitespace_free_integer_only @test:tests.test_timing_canonical_identity.CanonicalSerialisationTests.test_special_characters_escape_deterministically_and_round_trip @test:tests.test_timing_canonical_identity.CanonicalSerialisationTests.test_encoding_a_new_object_and_validating_existing_bytes_are_different_operations @test:tests.test_timing_canonical_identity.CanonicalSerialisationTests.test_digest_and_verification_primitives @test:tests.test_timing_canonical_identity.GoldenVectorTests.test_every_document_kind_has_a_golden_vector_with_a_fixed_digest @test:tests.test_timing_canonical_identity.GoldenVectorTests.test_the_golden_bytes_do_not_depend_on_the_process @test:tests.test_timing_canonical_identity.GoldenVectorTests.test_the_structure_vector
  Scenario: A timing document has exactly one canonical byte form and one content identity (pure domain layer)
    Given each of the four timing document kinds as an immutable domain value
    When it is encoded, hashed, decoded and compared with the committed golden vectors, in different processes
    Then the bytes are ASCII-escaped sorted compact integer-only JSON, the digest is the SHA-256 of exactly those bytes, valid content in any other byte layout is refused rather than rewritten, and nothing is stored, published or played

  @status:implemented @spec:A117 @adr:0043 @test:tests.test_timing_documents.HostileInputTests.test_invalid_json_and_encodings @test:tests.test_timing_documents.HostileInputTests.test_duplicate_keys_at_every_level @test:tests.test_timing_documents.HostileInputTests.test_nesting_and_malformed_collections @test:tests.test_timing_documents.HostileInputTests.test_unknown_kind_unsupported_and_malformed_schema @test:tests.test_timing_documents.HostileInputTests.test_a_newer_schema_is_never_partly_interpreted_or_downgraded @test:tests.test_timing_documents.HostileInputTests.test_unknown_and_missing_fields_at_every_object_level @test:tests.test_timing_documents.HostileInputTests.test_invalid_uuid_and_digest_syntax @test:tests.test_timing_documents.HostileInputTests.test_only_documented_refusals_ever_escape_for_any_single_hostile_substitution @test:tests.test_timing_documents.RangeTests.test_integers_are_exact_never_coerced @test:tests.test_timing_documents.RangeTests.test_extremely_large_integers_are_out_of_range_not_a_crash
  Scenario: A timing document that is not exactly understood is refused whole with a stable code (pure validator)
    Given timing document bytes with invalid JSON or UTF-8, a duplicate key, deep nesting, an unknown field, kind or value, a wrong type, a huge integer or a newer schema
    When the document is decoded
    Then it is refused with one documented code, never partly interpreted, downgraded, repaired or clamped, and no unexpected exception escapes; persistence, collection and object protection are later work

  @status:implemented @spec:A110 @adr:0043 @adr:0038 @test:tests.test_timing_documents.HostileInputTests.test_nothing_can_persist_phase_anchor_position_state_device_or_local_identity @test:tests.test_timing_documents.EntityTests.test_no_entity_field_can_hold_phase_anchor_position_live_state_device_local_identity_or_audio @test:tests.test_timing_documents.EntityTests.test_an_opening_prior_describes_tempo_only @test:tests.test_timing_documents.EntityTests.test_tempo_is_a_range_with_a_median_never_one_fixed_bpm @test:tests.test_timing_documents.ObservationTests.test_the_reference_is_a_class_never_a_device
  Scenario: No timing document can carry a beat phase, anchor, position, live state, device or local identity (pure schema)
    Given an attempt to store a beat phase, beat anchor, sample position, live tempo or tracking state, device identifier, cue identity or raw audio in any document and at any nesting level
    When the document is decoded
    Then it is refused as an unknown field, an opening prior carries tempo only, a tempo is a range with a median and the reference is a class of signal and never a device

  @status:implemented @spec:A118 @adr:0043 @adr:0040 @test:tests.test_timing_documents.StructuralBoundTests.test_every_list_limit_is_exact_and_one_over_is_a_structural_refusal @test:tests.test_timing_documents.StructuralBoundTests.test_associations_limit @test:tests.test_timing_documents.StructuralBoundTests.test_structural_limits_through_bytes_are_refused_while_the_document_is_tiny @test:tests.test_timing_documents.StructuralBoundTests.test_the_saturated_maximum_documents_fit_their_byte_bounds_and_round_trip @test:tests.test_timing_documents.ByteBoundTests.test_each_kinds_byte_bound_is_exact_at_the_boundary_and_one_over @test:tests.test_timing_documents.ByteBoundTests.test_a_structurally_valid_document_over_its_byte_bound_is_refused_by_the_byte_bound @test:tests.test_timing_documents.ByteBoundTests.test_a_small_document_over_a_structural_bound_is_refused_by_the_structural_bound @test:tests.test_timing_documents.ByteBoundTests.test_lists_are_never_truncated_to_fit
  Scenario: Structural limits and serialised byte limits are each enforced on their own and never truncate (pure document bounds)
    Given documents at and one beyond 40 passages, 4 transitions, 3 uncertainty codes, 64 source digests, 40 associations, 32 KiB and 4 KiB
    When they are encoded or decoded
    Then each limit has its own refusal code, a small document can fail a structural limit and a structurally valid one can fail its byte limit, nothing is truncated or dropped, and the saturated maximum documents fit; aggregate retention and admission are later work

  @status:implemented @spec:A117 @adr:0043 @adr:0037 @test:tests.test_timing_canonical_identity.StructureIdentityTests.test_restore_style_identity_remapping_keeps_the_digest @test:tests.test_timing_canonical_identity.StructureIdentityTests.test_labels_and_local_identities_are_not_in_the_canonical_input @test:tests.test_timing_canonical_identity.StructureIdentityTests.test_unrelated_library_changes_do_not_change_it @test:tests.test_timing_canonical_identity.StructureIdentityTests.test_every_change_of_approved_musical_structure_changes_it @test:tests.test_timing_canonical_identity.StructureIdentityTests.test_the_exact_requested_revision_matters_and_the_latest_is_never_substituted @test:tests.test_timing_canonical_identity.StructureIdentityTests.test_a_missing_asset_or_an_invalid_content_reference_is_refused
  Scenario: The portable structure identity follows musical structure and never local identity (pure domain layer)
    Given one exact published song revision and the same musical structure restored under remapped song, cue, layer and asset identities and labels
    When the portable structure digest is computed, and again after changing cue order, a cue, termination, layer order, audio content, bus or extent
    Then it is identical across the remapping and across unrelated library changes, it changes with every change of approved structure, the latest revision is never substituted and a missing asset is refused

  @status:implemented @spec:A117 @adr:0043 @adr:0036 @test:tests.test_timing_canonical_identity.VerificationTests.test_success_needs_no_observation_candidate_or_resolvable_provenance @test:tests.test_timing_canonical_identity.VerificationTests.test_missing_documents @test:tests.test_timing_canonical_identity.VerificationTests.test_digest_mismatches @test:tests.test_timing_canonical_identity.VerificationTests.test_wrong_kind_and_unsupported_schema_are_distinguished_from_everything_else @test:tests.test_timing_canonical_identity.VerificationTests.test_associations_must_match_the_actual_profile @test:tests.test_timing_canonical_identity.VerificationTests.test_ordinals_must_be_valid_for_the_declared_cue_count_and_the_count_for_the_actual_song @test:tests.test_timing_canonical_identity.VerificationTests.test_structure_mismatch_for_a_changed_song_or_the_wrong_song_revision @test:tests.test_timing_canonical_identity.VerificationTests.test_identity_mismatches @test:tests.test_timing_canonical_identity.VerificationTests.test_there_is_no_partial_result @test:tests.test_timing_canonical_identity.ApprovedMeaningTests.test_approved_associations_cannot_be_changed_while_keeping_the_previous_meaning_digest @test:tests.test_timing_canonical_identity.ApprovedMeaningTests.test_one_profile_serves_several_distinct_approved_meanings
  Scenario: An approved revision meaning verifies only as one complete meaning against the exact song revision (pure verification primitive)
    Given a revision document, its profile document and the exact song revision supplied by the caller, with no observation or candidate available
    When the approved revision is verified, and again with a missing, wrong-kind, newer-schema, altered, mis-associated or structurally mismatched document
    Then success returns only the fully verified meaning, each failure has its own refusal class, nothing is repaired, changed associations cannot keep the previous meaning digest, and no build is published, activated, declared playable or qualified

  @status:implemented @spec:A117 @adr:0043 @adr:0040 @test:tests.test_timing_canonical_identity.ApprovedMeaningTests.test_distinct_logical_revisions_may_share_identical_document_bytes @test:tests.test_timing_canonical_identity.ApprovedMeaningTests.test_changing_an_association_changes_the_approved_meaning_identity @test:tests.test_timing_canonical_identity.ApprovedMeaningTests.test_changing_the_structural_context_changes_the_identity @test:tests.test_timing_documents.EntityTests.test_a_logical_revision_uuid_is_never_a_digest @test:tests.test_timing_documents.EntityTests.test_the_six_kinds_of_timing_knowledge_are_separate_types @test:tests.test_timing_documents.PinTests.test_a_valid_pin_and_its_syntax @test:tests.test_timing_documents.PinTests.test_a_pin_carries_no_profile_digest_and_is_not_a_portable_document
  Scenario: Document identity, approved meaning identity, logical revision identity and the published pin stay distinct values (pure identities)
    Given two logical revisions that share identical document bytes and two revision documents that share one profile document
    When their identities and a published pin value are compared
    Then the revision UUID is never a digest, equal bytes never make equal logical revisions, a changed association or structure context is a different revision document, and a pin commits to a revision document and never to a profile alone; no catalog, build or store record exists yet

  @status:implemented @spec:A117 @adr:0043 @adr:0040 @test:tests.test_timing_canonical_identity.PublishedPinVerificationTests.test_a_pin_verifies_with_its_authoritative_logical_revision_record @test:tests.test_timing_canonical_identity.PublishedPinVerificationTests.test_a_pin_without_its_logical_record_is_refused_as_incomplete @test:tests.test_timing_canonical_identity.PublishedPinVerificationTests.test_the_reviewers_reproduction_two_logical_uuids_with_identical_digests @test:tests.test_timing_canonical_identity.PublishedPinVerificationTests.test_a_logical_revision_of_another_song_never_verifies_even_for_identical_structure @test:tests.test_timing_canonical_identity.PublishedPinVerificationTests.test_incorrect_revision_or_profile_digests_are_refused @test:tests.test_timing_canonical_identity.PublishedPinVerificationTests.test_restore_style_remapping_is_supported_with_a_remapped_local_record @test:tests.test_timing_canonical_identity.PublishedPinVerificationTests.test_distinct_logical_revisions_sharing_document_bytes_remain_distinct @test:tests.test_timing_canonical_identity.PublishedPinVerificationTests.test_there_is_no_function_that_reports_a_pin_verified_from_documents_alone @test:tests.test_timing_canonical_identity.VerificationTests.test_document_only_verification_needs_no_pin_catalog_or_publication_record
  Scenario: A published timing pin verifies only with its authoritative logical revision record and song association (pure verification primitive)
    Given a pin, the authoritative logical revision record of a song, the revision and profile documents and the exact song revision
    When the pin is verified, and again without the record, with another logical revision UUID, with the record of another song of identical structure, or with a wrong digest
    Then only the complete dependency verifies, each failure has a stable refusal code, document-only verification stays a separate result that is never reported as a verified pin, and this establishes document and dependency consistency, not playback readiness or hardware qualification

  @status:implemented @spec:A117 @adr:0043 @adr:0037 @test:tests.test_timing_canonical_identity.StrictStructureResolutionTests.test_the_reviewers_reproduction_duplicate_assets_with_different_content @test:tests.test_timing_canonical_identity.StrictStructureResolutionTests.test_a_duplicate_referenced_asset_is_refused_even_when_both_records_agree @test:tests.test_timing_canonical_identity.StrictStructureResolutionTests.test_a_duplicate_unreferenced_asset_does_not_influence_the_selected_structure @test:tests.test_timing_canonical_identity.StrictStructureResolutionTests.test_duplicate_selected_song_identity_is_refused_in_both_orders @test:tests.test_timing_canonical_identity.StrictStructureResolutionTests.test_duplicate_selected_revision_identity_is_refused_in_both_orders @test:tests.test_timing_canonical_identity.StrictStructureResolutionTests.test_a_malformed_cue_layer_termination_extent_or_bus_is_refused @test:tests.test_timing_canonical_identity.StrictStructureResolutionTests.test_missing_and_malformed_content_references @test:tests.test_timing_canonical_identity.StrictStructureResolutionTests.test_valid_unrelated_library_changes_do_not_influence_the_identity @test:tests.test_timing_canonical_identity.StrictStructureResolutionTests.test_restore_style_remapping_and_exact_revision_selection_still_hold
  Scenario: The portable structure identity refuses ambiguous or malformed selected structure and is unaffected by unrelated content (pure resolution)
    Given a library with duplicated or conflicting song, revision or asset identities, malformed cues or layers, or missing and malformed content references, and one with only unrelated changes
    When the structure of one exact song revision is resolved
    Then no first or last match is ever chosen, ambiguity and malformed selected structure are refused with stable codes, unrelated library content cannot change the identity or cause a refusal, and restore-style identity remapping keeps the identity

  @status:implemented @spec:A117 @adr:0043 @adr:0040 @adr:0038 @test:tests.test_timing_passages_attribution.PassageOnlyKnowledgeTests.test_every_kind_round_trips_with_specific_passages_and_no_whole_song_passage @test:tests.test_timing_passages_attribution.PassageOnlyKnowledgeTests.test_one_passage_and_several_passages_without_p0_are_valid_observations @test:tests.test_timing_passages_attribution.PassageOnlyKnowledgeTests.test_an_empty_passage_collection_is_refused_in_every_kind @test:tests.test_timing_passages_attribution.PassageOnlyKnowledgeTests.test_a_candidate_from_passage_only_evidence_and_an_approved_passage_only_profile @test:tests.test_timing_passages_attribution.PassageOnlyKnowledgeTests.test_a_passage_only_revision_verifies_and_exposes_no_whole_song_knowledge @test:tests.test_timing_passages_attribution.PassageOnlyKnowledgeTests.test_a_full_song_profile_with_p0_still_verifies_and_exposes_p0 @test:tests.test_timing_passages_attribution.PassageOnlyKnowledgeTests.test_associations_must_cover_exactly_the_passages_present @test:tests.test_timing_passages_attribution.PassageOnlyKnowledgeTests.test_p0_in_the_profile_requires_its_null_association_and_other_passages_need_a_valid_ordinal @test:tests.test_timing_passages_attribution.PassageOnlyKnowledgeTests.test_several_passages_may_share_a_cue_but_that_never_selects_one @test:tests.test_timing_passages_attribution.PassageOnlyKnowledgeTests.test_there_is_no_implicit_fallback_between_passage_and_song_knowledge @test:tests.test_timing_passages_attribution.PassageOnlyKnowledgeTests.test_nothing_in_a_passage_only_document_becomes_a_song_level_tempo @test:tests.test_timing_passages_attribution.PassageOnlyKnowledgeTests.test_the_absent_opening_prior_is_distinct_from_missing_passages_and_from_uncertainty @test:tests.test_timing_documents.PassageSetTests.test_the_whole_song_passage_p0_is_optional_but_at_least_one_passage_is_required @test:tests.test_timing_canonical_identity.GoldenVectorTests.test_the_passage_only_vectors_are_golden_too_and_hold_no_whole_song_passage
  Scenario: Timing knowledge may describe specific passages without whole-song knowledge and never invents a song-level prior (pure document layer)
    Given an observation, candidate, approved profile and revision for specific passages only, and others with the whole-song passage
    When they are encoded, decoded and verified against the exact song revision
    Then at least one passage is required, no p0 is ever synthesised, associations cover exactly the passages present, passage knowledge never becomes song-level knowledge or the reverse, several passages for one cue stay visible as ambiguous, and no learning, selection or playback behaviour is implied

  @status:implemented @spec:A117 @adr:0043 @adr:0040 @adr:0039 @test:tests.test_timing_passages_attribution.ObservationAttributionTests.test_identical_p1_keys_referring_to_different_cue_ordinals_are_different_musical_passages @test:tests.test_timing_passages_attribution.ObservationAttributionTests.test_identical_p1_keys_in_different_structures_are_different_musical_passages @test:tests.test_timing_passages_attribution.ObservationAttributionTests.test_the_same_context_is_recognised_across_observations_only_by_structure_and_ordinal @test:tests.test_timing_passages_attribution.ObservationAttributionTests.test_attribution_survives_local_identity_remapping_byte_for_byte @test:tests.test_timing_passages_attribution.ObservationAttributionTests.test_attribution_changes_when_the_structure_or_the_association_changes @test:tests.test_timing_passages_attribution.ObservationAttributionTests.test_the_attribution_covers_exactly_the_observed_passage_keys @test:tests.test_timing_passages_attribution.ObservationAttributionTests.test_invalid_ordinals_and_associations_are_refused @test:tests.test_timing_passages_attribution.ObservationAttributionTests.test_whole_song_and_specific_passage_scope @test:tests.test_timing_passages_attribution.ObservationAttributionTests.test_a_retained_observation_keeps_its_original_meaning_when_other_associations_are_created_later @test:tests.test_timing_passages_attribution.ObservationAttributionTests.test_attribution_is_mandatory_closed_and_cannot_hold_local_identity
  Scenario: A retained timing observation carries immutable portable attribution to the exact song structure it observed (pure document layer)
    Given observations whose document-local passage keys coincide but whose cue ordinals or structures differ
    When their attribution is compared, remapped, changed or read after later associations exist
    Then passage keys never identify a musical passage by themselves, the attribution is part of the observation bytes and holds no local identity, it survives local identity remapping, and a historical observation is never reinterpreted

  @status:implemented @spec:A117 @adr:0043 @adr:0040 @test:tests.test_timing_passages_attribution.EvidenceSpanTests.test_a_reliable_span_round_trips_through_candidates_and_approved_profiles @test:tests.test_timing_passages_attribution.EvidenceSpanTests.test_unknown_and_unreliable_clock_information_is_explicit_and_manufactures_no_timestamp @test:tests.test_timing_passages_attribution.EvidenceSpanTests.test_date_ordering_and_conventions @test:tests.test_timing_passages_attribution.EvidenceSpanTests.test_the_counts_must_sum_to_the_observation_count @test:tests.test_timing_passages_attribution.EvidenceSpanTests.test_the_span_is_closed_and_mandatory_in_the_bytes @test:tests.test_timing_passages_attribution.EvidenceSpanTests.test_the_span_is_aggregate_and_no_passage_carries_freshness @test:tests.test_timing_passages_attribution.EvidenceSpanTests.test_provenance_stays_valid_when_the_source_observations_no_longer_resolve @test:tests.test_timing_passages_attribution.EvidenceSpanTests.test_whole_song_and_passage_specific_evidence_use_the_same_span @test:tests.test_timing_passages_attribution.EvidenceSpanTests.test_approved_documents_are_immutable_and_the_span_cannot_be_edited_in_place @test:tests.test_timing_passages_attribution.EvidenceSpanTests.test_dates_are_never_identity_or_ordering_inputs
  Scenario: Candidate and approved timing provenance keep a bounded, self-contained evidence span (pure document layer)
    Given candidate and approved profile documents whose source observations no longer exist, with reliable, unreliable and unavailable clocks
    When they are validated and encoded
    Then the span holds counts by clock state and the earliest and latest reliable dates only, no timestamp is manufactured, the span is aggregate and implies no per-passage freshness, and no expiry or eligibility policy is introduced

  # ---- V4T T2: timing persistence, catalog format 2 and admission (implemented in PR 35; software and real-temporary-filesystem tests only) ----

  @status:implemented @spec:A117 @adr:0043 @test:tests.test_store_evidence_classification.KnownEvidenceMustStillBeTheEvidenceTests.test_the_independent_reproduction_a_corrupted_known_export_intent_blocks_a_timing_mutation @test:tests.test_store_evidence_classification.KnownEvidenceMustStillBeTheEvidenceTests.test_a_different_transaction_kind_is_refused @test:tests.test_store_evidence_classification.KnownEvidenceMustStillBeTheEvidenceTests.test_previously_confirmed_durable_residue_that_is_later_corrupted_blocks_mutation @test:tests.test_store_evidence_classification.KnownEvidenceMustStillBeTheEvidenceTests.test_a_legitimate_unchanged_export_intent_blocks_nothing_and_still_protects_its_closure
  Scenario: A known pending intent keeps its safe classification only while its current content is the validated content (F14)
    Given a legitimate export intent or confirmed commit residue whose file is later corrupted, replaced or re-identified
    When any generation-changing operation is requested
    Then it is refused with the evidence preserved, and an unchanged legitimate export intent still blocks nothing

  @status:implemented @spec:A117 @adr:0043 @test:tests.test_store_timing_publication_guard.ReproductionTests.test_the_32_to_33_capability_reproduction_is_refused_by_ordinary_publication @test:tests.test_store_timing_publication_guard.RestorationTests.test_the_atomic_library_and_build_restoration_is_refused_without_committing_either_part @test:tests.test_store_timing_publication_guard.AdmissionInvariantTests.test_a_publication_involving_only_unrelated_songs_is_not_blocked_by_an_oversized_timing_song
  Scenario: Publication and restoration cannot make a timing-bearing song's Full scope unrecoverable through inherited capability provenance (F15)
    Given a timing-bearing song whose Full scope is viable and a build that would make it inherit more requirements than an archive may carry
    When the build is published or restored
    Then the operation is refused before anything is written, and unrelated publications are unaffected


  @status:implemented @spec:A117 @adr:0043 @test:tests.test_backup_worker_admission.SixtyFiveSongSetlistTests.test_explicitly_launching_the_known_non_executable_plan_refuses_before_anything_is_created @test:tests.test_backup_worker_admission.RevalidationTests.test_a_previously_executable_plan_that_became_structurally_inadmissible_is_refused @test:tests.test_backup_worker_admission.TimingGuardAtTheWorkerTests.test_a_timing_dependent_full_backup_cannot_be_executed_by_the_worker
  Scenario: The backup worker re-derives the plan and refuses a non-executable one before any write (F08)
    Given a plan whose revalidated decision is not executable (a 65-song setlist, changed constraints or a timing dependency)
    When the worker is launched with its matching plan identity
    Then it refuses before acquiring an attempt: no attempt, intent, receipt, partial archive, payload or removal offer exists

  @status:implemented @spec:A117 @adr:0043 @test:tests.test_timing_viability_format.FormatFollowsTheSelectionTests.test_a_timing_independent_selection_is_the_same_in_a_format_1_and_a_format_2_store @test:tests.test_timing_viability_format.FormatFollowsTheSelectionTests.test_the_first_timing_record_introduces_the_format_2_dependency_and_a_viable_32_becomes_an_unviable_33 @test:tests.test_timing_viability_format.OversizedScopesCompareDimensionByDimensionTests.test_a_manifest_that_grows_while_the_chunk_count_stays_violated_is_worsened @test:tests.test_timing_viability_format.ChunkArithmeticTests.test_the_chunk_list_arithmetic_equals_the_serialiser_across_decimal_width_boundaries @test:tests.test_timing_viability_format.SerialisedWidthTests.test_a_valid_unicode_writer_version_never_exceeds_the_measurement @test:tests.test_timing_viability_format.DependencyAwareLibraryGuardTests.test_renaming_a_referenced_asset_that_pushes_the_manifest_over_its_limit_is_refused
  Scenario: Archive format follows the selection and oversized scopes are measured exactly in serialised bytes (F09, F10)
    Given selections with and without retained timing records, oversized chunk counts, Unicode write-time fields and asset renames
    When admission measures the projected state with the one evaluator
    Then the format is the lowest compatible for the selection, nothing is a lower bound, and growth in any dimension is refused

  @status:implemented @spec:A117 @adr:0043 @test:tests.test_store_timing_meaning.IncoherentMeaningTests.test_an_unknown_structure @test:tests.test_store_timing_meaning.CoherentMeaningTests.test_a_historical_approval_stays_valid_after_the_song_gets_a_different_later_revision @test:tests.test_store_evidence_classification.UnknownEvidenceBlocksEveryGenerationChangingOperationTests.test_the_review_reproduction_an_ordinary_commit_cannot_advance_the_generation_around_unreadable_evidence @test:tests.test_store_timing_association_input.CandidateCreationTests.test_the_review_reproduction_a_key_ops_is_not_a_valueerror
  Scenario: Approved meaning, transaction evidence and malformed requests are handled by one authority (F11, F12, F13)
    Given a structurally mismatched approval, unreadable pending evidence and a malformed association key
    When the store is inspected or an operation is requested
    Then the store is not ready and collection is refused, no generation-changing operation proceeds, and the request is a stable refusal that changes nothing

  # Nothing here is hardware evidence (A21, A22, A42, A46, A117, A118 and I34 stay NOT RUN), plays timing, publishes a pin or enables adaptive_timing.

  @status:implemented @spec:A117 @adr:0043 @test:tests.test_store_timing_format.EnableTests.test_a_second_transition_is_refused_and_there_is_no_way_back @test:tests.test_store_timing_format.EnableTests.test_an_uncertain_store_refuses_the_transition @test:tests.test_store_timing_format.EnableTests.test_every_timing_mutator_on_a_format1_store_refuses_and_changes_nothing @test:tests.test_store_timing_format.EnableTests.test_it_is_refused_while_a_transaction_is_unresolved @test:tests.test_store_timing_format.EnableTests.test_it_needs_management_authority_and_explicit_authorisation_and_idle_and_a_fresh_revision @test:tests.test_store_timing_format.EnableTests.test_the_transition_writes_no_object_build_selection_or_audio @test:tests.test_store_timing_format.EnableTests.test_timing_is_not_a_playback_capability @test:tests.test_store_timing_format.FormatTests.test_the_marker_selection_and_builds_stay_format_1 @test:tests.test_store_timing_format.FormatTests.test_the_transition_makes_a_semantically_identical_format2_catalog_one_generation_later
  Scenario: The timing transition to store format 2 is explicit, authorised, one-way and changes nothing else
    Given a format 1 store with a retained library and an active performance
    When the operator explicitly enables timing knowledge in management mode while idle
    Then one ordinary transaction commits a semantically identical format 2 catalog with an empty timing section, no object, build, selection or audio changes, it can never be repeated or reversed, and nothing is started

  @status:implemented @spec:A117 @adr:0043 @test:tests.test_store_timing_older_release.OlderReaderTests.test_after_the_transition_it_refuses_at_the_catalog_before_any_mutation_and_changes_no_byte @test:tests.test_store_timing_older_release.OlderReaderTests.test_before_the_transition_the_older_reader_still_works_and_may_write @test:tests.test_store_timing_older_release.OlderReaderTests.test_it_stays_refused_with_timing_documents_present_and_after_every_working_record_is_removed @test:tests.test_store_timing_older_release.OlderReaderTests.test_the_golden_fixtures_and_the_frozen_reader_are_untouched @test:tests.test_store_timing_older_release.OlderReaderTests.test_the_marker_is_still_format_1_so_the_fence_is_the_catalog
  Scenario: An older release refuses a format 2 store at the catalog before any mutation and a format 1 store stays usable until the transition
    Given a store before and after the explicit transition and the frozen V4.3 reader
    When the older reader opens each
    Then before the transition it works unchanged; after it, it reports the catalog as unsupported, mutates nothing and no byte changes, also after every working record was removed

  @status:implemented @spec:A117 @adr:0043 @test:tests.test_store_timing_format.StrictDecodingTests.test_a_candidate_may_not_be_based_on_an_unretained_revision @test:tests.test_store_timing_format.StrictDecodingTests.test_a_missing_timing_section_in_format2_is_corrupt @test:tests.test_store_timing_format.StrictDecodingTests.test_a_sequence_beyond_the_generation_is_corrupt @test:tests.test_store_timing_format.StrictDecodingTests.test_a_timing_section_in_format1_is_corrupt @test:tests.test_store_timing_format.StrictDecodingTests.test_a_working_association_needs_a_candidate_and_p0_maps_to_null @test:tests.test_store_timing_format.StrictDecodingTests.test_an_empty_song_record_is_corrupt @test:tests.test_store_timing_format.StrictDecodingTests.test_an_unknown_song_is_corrupt @test:tests.test_store_timing_format.StrictDecodingTests.test_an_unknown_state_is_corrupt @test:tests.test_store_timing_format.StrictDecodingTests.test_duplicate_logical_revisions_are_corrupt_but_equal_document_bytes_are_not @test:tests.test_store_timing_format.StrictDecodingTests.test_duplicates_are_corrupt @test:tests.test_store_timing_format.StrictDecodingTests.test_invalid_identities_are_corrupt @test:tests.test_store_timing_format.StrictDecodingTests.test_order_follows_the_catalog_sequence_not_the_clock @test:tests.test_store_timing_format.StrictDecodingTests.test_revision_indexes_are_dense_from_one @test:tests.test_store_timing_format.StrictDecodingTests.test_supersedes_must_name_an_earlier_record @test:tests.test_store_timing_format.StrictDecodingTests.test_the_catalog_objects_must_equal_exactly_the_roots @test:tests.test_store_timing_format.StrictDecodingTests.test_unknown_keys_anywhere_are_corrupt @test:tests.test_store_timing_format.FormatTests.test_a_round_trip_is_byte_identical
  Scenario: The format 2 catalog decodes strictly: unknown keys, states, identities, duplicates, disorder and dangling references are corruption
    Given a format 2 catalog with one deviation from the accepted schema
    When the store decodes it
    Then it is STORE_CORRUPT and nothing partial is accepted; equal document bytes of distinct logical revisions are legal

  @status:implemented @spec:A117 @adr:0043 @adr:0039 @test:tests.test_store_timing_transition.AuthorityTests.test_an_explicit_authorisation_idle_and_fresh_revision_are_each_required @test:tests.test_store_timing_transition.AuthorityTests.test_approval_needs_creative_or_rehearsal_and_never_management @test:tests.test_store_timing_transition.AuthorityTests.test_only_rehearsal_may_retain_an_observation @test:tests.test_store_timing_transition.AuthorityTests.test_performance_has_no_timing_write_path_at_all @test:tests.test_store_timing_transition.AuthorityTests.test_reset_is_management_only
  Scenario: PERFORMANCE has no timing write path and each timing operation needs its authority, explicit authorisation, idle and a fresh revision
    Given every timing operation and every mode
    When a timing write is attempted
    Then PERFORMANCE and unknown modes are refused with TIMING_WRITE_FORBIDDEN, observation retention is REHEARSAL only, approval needs CREATIVE or REHEARSAL, reset needs MANAGEMENT, and nothing changes on refusal

  @status:implemented @spec:A117 @adr:0043 @adr:0040 @test:tests.test_store_timing_transition.ObserveCandidateTests.test_a_candidate_names_its_base_revision_consistently @test:tests.test_store_timing_transition.ObserveCandidateTests.test_a_document_is_validated_from_its_actual_bytes_kind_and_canonical_form @test:tests.test_store_timing_transition.ObserveCandidateTests.test_a_duplicate_run_or_document_is_refused @test:tests.test_store_timing_transition.ObserveCandidateTests.test_a_working_association_needs_a_candidate @test:tests.test_store_timing_transition.ObserveCandidateTests.test_an_invalid_candidate_leaves_the_observation_unretained_too @test:tests.test_store_timing_transition.ObserveCandidateTests.test_an_observation_and_its_candidate_commit_atomically_in_one_generation @test:tests.test_store_timing_transition.ObserveCandidateTests.test_an_observation_of_a_structure_the_song_never_had_is_refused @test:tests.test_store_timing_transition.ObserveCandidateTests.test_an_unknown_song_is_refused @test:tests.test_store_timing_transition.ObserveCandidateTests.test_the_association_must_name_exactly_the_candidates_passages_and_map_p0_to_none @test:tests.test_store_timing_transition.ObserveCandidateTests.test_the_latest_candidate_is_the_last_in_catalog_order_not_the_newest_by_any_clock @test:tests.test_store_timing_transition.ApproveTests.test_a_second_approval_supersedes_the_first_and_never_touches_it @test:tests.test_store_timing_transition.ApproveTests.test_approval_binds_the_meaning_to_the_exact_revision_structure_not_a_name @test:tests.test_store_timing_transition.ApproveTests.test_approval_writes_profile_and_revision_in_one_transaction_with_a_new_identity @test:tests.test_store_timing_transition.ApproveTests.test_equal_document_bytes_do_not_collapse_logical_revisions @test:tests.test_store_timing_transition.ApproveTests.test_the_exact_reviewed_candidate_and_working_association_are_required @test:tests.test_store_timing_transition.ApproveTests.test_the_song_revision_must_be_a_published_revision_of_this_song
  Scenario: An observation and its candidate commit atomically; a candidate never becomes approved without an explicit reviewed approval
    Given an enabled store and valid timing documents
    When a run is retained with its candidate, or a candidate is approved
    Then both commit in one generation or neither does, documents are validated from their bytes, the latest candidate is the last in catalog order, approval needs the exact reviewed candidate and association and creates a new immutable revision without touching earlier revisions, builds or selection

  @status:implemented @spec:A117 @adr:0043 @adr:0040 @test:tests.test_store_timing_transition.RetireReturnTests.test_retire_is_a_state_change_only @test:tests.test_store_timing_transition.RetireReturnTests.test_retiring_twice_or_an_unknown_revision_is_refused @test:tests.test_store_timing_transition.RetireReturnTests.test_return_creates_a_new_logical_revision_reusing_the_documents_and_writes_no_object @test:tests.test_store_timing_transition.RetireReturnTests.test_return_is_refused_against_a_structure_the_earlier_meaning_was_not_approved_for @test:tests.test_store_timing_transition.DiscardResetTests.test_discarding_an_observation_leaves_everything_else @test:tests.test_store_timing_transition.DiscardResetTests.test_discarding_an_older_candidate_keeps_the_current_association @test:tests.test_store_timing_transition.DiscardResetTests.test_discarding_the_current_candidate_removes_its_working_association @test:tests.test_store_timing_transition.DiscardResetTests.test_exactly_one_target_is_required_and_an_approved_revision_is_never_a_target @test:tests.test_store_timing_transition.DiscardResetTests.test_no_dangling_association_survives_any_removal @test:tests.test_store_timing_transition.DiscardResetTests.test_reset_refuses_a_set_the_operator_did_not_review @test:tests.test_store_timing_transition.DiscardResetTests.test_reset_removes_all_working_data_and_never_an_approved_revision @test:tests.test_store_timing_transition.DiscardResetTests.test_unreferenced_working_documents_are_collected_only_by_recovery_and_approved_ones_never
  Scenario: Retire, return, discard and reset change only what they name and never remove an approved revision
    Given a song with approved revisions, candidates and observations
    When one is retired, returned to, discarded or reset
    Then retire changes a state only, return creates a new logical revision reusing the same documents and is refused for another structure, discard and reset remove working data only with no dangling association and the store stays format 2

  @status:implemented @spec:A118 @adr:0043 @adr:0040 @test:tests.test_store_timing_transition.BoundTests.test_document_byte_bounds_are_a_stable_refusal_before_anything_is_written @test:tests.test_store_timing_transition.BoundTests.test_sixteen_revisions_including_retired_are_accepted_and_the_seventeenth_refused @test:tests.test_store_timing_transition.BoundTests.test_the_catalog_admission_ceiling_is_measured_on_the_projected_canonical_bytes @test:tests.test_store_timing_transition.BoundTests.test_the_constants_are_the_confirmed_values @test:tests.test_store_timing_transition.BoundTests.test_the_production_constructors_refuse_more_than_forty_passages @test:tests.test_store_timing_transition.BoundTests.test_the_store_wide_bounds_are_checked_on_the_records @test:tests.test_store_timing_transition.BoundTests.test_the_unique_document_bound_is_the_sum_of_the_per_kind_bounds @test:tests.test_store_timing_transition.BoundTests.test_three_candidates_are_accepted_and_the_fourth_refused @test:tests.test_store_timing_transition.BoundTests.test_twelve_observations_are_accepted_and_the_thirteenth_refused
  Scenario: Every confirmed timing limit is enforced at its boundary and one beyond, refused before commit, never silently trimmed
    Given the confirmed per-song, per-store, per-document and catalog limits
    When a change reaches or passes a limit
    Then it is accepted at the limit and refused beyond it with TIMING_BOUND_EXCEEDED and a stable constraint, and nothing is trimmed or changed

  @status:implemented @spec:A118 @adr:0043 @adr:0036 @test:tests.test_store_timing_retention.RootTests.test_an_in_flight_transaction_protects_its_documents_as_a_pending_root @test:tests.test_store_timing_retention.RootTests.test_every_record_roots_exactly_its_documents @test:tests.test_store_timing_retention.RootTests.test_informational_source_digests_are_not_dependencies @test:tests.test_store_timing_retention.RootTests.test_the_audio_roots_are_unchanged_by_timing @test:tests.test_store_timing_retention.RootTests.test_the_catalog_objects_equal_exactly_the_roots_and_the_category_is_timing @test:tests.test_store_timing_retention.NeverAutoCollectTests.test_a_truly_unreferenced_object_is_collected_as_before @test:tests.test_store_timing_retention.NeverAutoCollectTests.test_recovery_never_collects_a_retained_timing_record_however_old @test:tests.test_store_timing_retention.FailClosedTests.test_an_unreadable_root_refuses_collection @test:tests.test_store_timing_retention.FailClosedTests.test_hash_mismatch @test:tests.test_store_timing_retention.FailClosedTests.test_missing @test:tests.test_store_timing_retention.FailClosedTests.test_the_right_hash_but_a_wrong_kind_is_invalid @test:tests.test_store_timing_retention.FailClosedTests.test_unparseable_and_unknown_schema_content_is_invalid @test:tests.test_store_timing_retention.FailClosedTests.test_verify_reports_an_invalid_timing_document_by_name_of_the_problem @test:tests.test_store_timing_retention.FailClosedTests.test_wrong_size @test:tests.test_store_timing_retention.InventoryTests.test_the_timing_category_is_placed_on_performance_storage_only_with_a_one_gib_ceiling @test:tests.test_store_timing_retention.InventoryTests.test_timing_objects_are_reported_in_their_own_category_and_usage
  Scenario: Retained timing records are exact retention roots, informational digests are not dependencies, and retention fails closed
    Given retained observations, candidates and approved revisions
    When recovery, verification or collection runs
    Then the catalog objects equal exactly the roots, a missing, damaged, wrong-kind, invalid or unreadable root refuses all collection, and no retained timing record is ever collected automatically

  @status:implemented @spec:A21 @spec:A118 @adr:0043 @adr:0036 @requires-hardware @test:tests.test_store_timing_recovery.DeathAtEveryBoundaryTests.test_a_death_after_the_catalog_rename_leaves_the_complete_new_state @test:tests.test_store_timing_recovery.DeathAtEveryBoundaryTests.test_a_death_before_the_catalog_rename_leaves_the_old_state_exactly @test:tests.test_store_timing_recovery.DeathAtEveryBoundaryTests.test_enable_timing_never_leaves_a_timing_intent_or_document_before_the_boundary @test:tests.test_store_timing_recovery.DeathAtEveryBoundaryTests.test_every_operation_survives_a_killed_process_at_every_boundary @test:tests.test_store_timing_recovery.InjectedFailureTests.test_a_cleanup_failure_after_the_commit_never_undoes_it_and_stays_accounted @test:tests.test_store_timing_recovery.InjectedFailureTests.test_a_failed_directory_sync_after_the_rename_is_uncertain_not_failed_and_reconciles @test:tests.test_store_timing_recovery.InjectedFailureTests.test_a_failed_reservation_settlement_is_surfaced_and_does_not_change_the_commit @test:tests.test_store_timing_recovery.InjectedFailureTests.test_an_interrupted_object_write_leaves_no_partial_document_under_its_name @test:tests.test_store_timing_recovery.InjectedFailureTests.test_eio_at_every_boundary_is_either_nothing_committed_or_visibly_unconfirmed @test:tests.test_store_timing_recovery.InjectedFailureTests.test_enospc_at_every_physical_write_commits_nothing_and_leaves_no_residue
  Scenario: Timing transactions survive death, EIO, ENOSPC and unconfirmed durability at every boundary (real child processes in a temporary filesystem)
    Given every timing operation at every announced durability boundary
    When the process dies or the filesystem fails there
    Then the store is the old state or the complete new state, no partial document or intent survives, an uncertain commit blocks every timing mutation until reconciled, and cleanup or settlement failures never undo a commit

  @status:implemented @spec:A22 @spec:A118 @adr:0043 @adr:0044 @adr:0020 @test:tests.test_store_timing_admission.AdmissionTests.test_a_category_ceiling_is_a_ceiling_not_a_reservation_and_is_enforced @test:tests.test_store_timing_admission.AdmissionTests.test_a_refused_reservation_changes_nothing_and_evicts_nothing @test:tests.test_store_timing_admission.AdmissionTests.test_reuse_of_an_existing_document_writes_no_object_and_still_commits_the_catalog @test:tests.test_store_timing_admission.AdmissionTests.test_the_ledger_is_settled_with_the_actual_bytes_after_each_operation @test:tests.test_store_timing_admission.StorageDomainIndependenceTests.test_a_missing_or_full_creative_disk_does_not_affect_timing @test:tests.test_store_timing_admission.StorageDomainIndependenceTests.test_a_single_filesystem_installation_works @test:tests.test_store_timing_admission.StorageDomainIndependenceTests.test_the_timing_category_is_refused_on_the_creative_domain @test:tests.test_store_timing_admission.StorageDomainIndependenceTests.test_timing_uses_the_one_performance_ledger_and_no_second_ledger_exists
  Scenario: Timing admission uses the one performance ledger, never evicts, and does not depend on the creative disk
    Given the performance filesystem and an absent, full or separate creative filesystem
    When a timing transaction is admitted
    Then it reserves, rechecks and settles the actual bytes on the performance ledger only, a category ceiling is a ceiling and not a reservation, nothing is evicted, and the creative disk or a single filesystem changes nothing

  @status:implemented @spec:A118 @adr:0043 @adr:0040 @test:tests.test_timing_viability.LimitsTests.test_the_limits_are_read_from_their_authoritative_definitions @test:tests.test_timing_viability.LimitsTests.test_there_is_one_chunk_size_contract @test:tests.test_timing_viability.LogicalAssetAccountingTests.test_8192_distinct_identities_sharing_one_digest_are_viable_and_the_real_validator_agrees @test:tests.test_timing_viability.LogicalAssetAccountingTests.test_8193_distinct_identities_sharing_one_digest_are_refused_and_the_real_validator_agrees @test:tests.test_timing_viability.LogicalAssetAccountingTests.test_many_songs_sharing_the_same_identities_are_not_multiplied @test:tests.test_timing_viability.LogicalAssetAccountingTests.test_songs_sharing_content_under_different_identities_count_each_identity @test:tests.test_timing_viability.LogicalAssetAccountingTests.test_timing_documents_are_dependency_digests_and_never_library_asset_identities @test:tests.test_timing_viability.LogicalAssetAccountingTests.test_mixed_audio_and_timing_closure_counts_against_the_one_digest_bound @test:tests.test_timing_viability.EveryDimensionAtItsBoundaryTests.test_chunks @test:tests.test_timing_viability.EveryDimensionAtItsBoundaryTests.test_asset_bytes @test:tests.test_timing_viability.EveryDimensionAtItsBoundaryTests.test_total_payload_bytes_the_review_reproduction @test:tests.test_timing_viability.EveryDimensionAtItsBoundaryTests.test_gains @test:tests.test_timing_viability.EveryDimensionAtItsBoundaryTests.test_required_capabilities @test:tests.test_timing_viability.EveryDimensionAtItsBoundaryTests.test_reserved_and_creative_metadata_use_the_validators_own_accounting @test:tests.test_timing_viability.EveryDimensionAtItsBoundaryTests.test_the_manifest_bound_with_the_real_timing_block_serialiser @test:tests.test_timing_viability.EveryDimensionAtItsBoundaryTests.test_the_chunk_count_depends_on_the_chunk_size_the_writer_may_use @test:tests.test_timing_viability.MeasurementIsConservativeTests.test_the_evaluator_is_bounded_for_an_adversarial_chunk_count @test:tests.test_timing_viability.JudgeTests.test_a_recoverable_scope_stays_recoverable_up_to_the_limit_and_not_beyond @test:tests.test_timing_viability.JudgeTests.test_a_reduction_in_one_dimension_never_offsets_growth_in_another @test:tests.test_timing_viability.PurityTests.test_no_io_clock_thread_or_process_module_is_imported_and_open_is_never_called @test:tests.test_store_timing_admission.ViabilityAdmissionTests.test_an_already_oversized_scope_may_not_worsen_but_an_improving_change_is_allowed @test:tests.test_store_timing_admission.ViabilityAdmissionTests.test_an_unevaluable_scope_fails_closed
  Scenario: The backup viability evaluator judges each dimension independently and never lets a scope become or get worse unrecoverable
    Given a scope that is recoverable, newly created, already oversized, improving or unrelated
    When a timing change is admitted
    Then fourteen structural dimensions read from their authoritative definitions are judged independently on the real serialisers and the real chunk count, distinct logical asset identities are never collapsed by equal digests, a recoverable scope stays recoverable, a new scope must be recoverable, an oversized dimension may not worsen, a reduction never offsets growth elsewhere, an improving change is allowed, an unrelated oversized scope never blocks, an unmeasurable scope fails closed and the evaluator is pure and bounded

  @status:implemented @spec:A117 @spec:A118 @adr:0043 @test:tests.test_store_timing_admission.DefensiveBackupGuardTests.test_a_timing_song_is_never_reported_fully_backed_up_by_a_legacy_receipt @test:tests.test_store_timing_admission.DefensiveBackupGuardTests.test_a_song_without_timing_keeps_its_coverage_exactly @test:tests.test_store_timing_admission.DefensiveBackupGuardTests.test_archive_and_delete_of_a_song_holding_timing_is_refused_by_the_store @test:tests.test_store_timing_admission.LibraryMutationGuardTests.test_a_song_that_holds_timing_cannot_be_removed_by_a_library_edit @test:tests.test_store_timing_admission.LibraryMutationGuardTests.test_editing_a_timing_song_into_an_unviable_backup_is_refused @test:tests.test_backup_timing_guard.ResolvedSourceTests.test_the_review_reproduction_a_published_build_whose_timing_song_left_the_editable_setlist @test:tests.test_backup_timing_guard.ResolvedSourceTests.test_the_active_or_latest_published_build_selected_implicitly_is_guarded_too @test:tests.test_backup_timing_guard.ResolvedSourceTests.test_a_stale_plan_cannot_bypass_the_guard @test:tests.test_backup_timing_guard.ResolvedSourceTests.test_the_check_after_a_stale_plan_is_refused_at_the_worker_too @test:tests.test_backup_timing_guard.ResolvedSourceTests.test_no_removal_is_offered_for_a_refused_backup @test:tests.test_backup_timing_guard.StoreAdmissionTests.test_the_store_itself_refuses_a_full_attempt_for_timing_knowledge @test:tests.test_backup_timing_guard.TimingIndependentTests.test_a_timing_independent_full_backup_succeeds_and_is_a_v43_format_1_archive @test:tests.test_backup_timing_guard.TimingIndependentTests.test_a_timing_independent_performance_backup_of_a_published_build_succeeds @test:tests.test_backup_timing_guard.TimingIndependentTests.test_an_older_build_without_the_timing_song_is_exportable_in_full_while_the_new_setlist_is_not @test:tests.test_backup_timing_guard.PlanningStructuralContractTests.test_a_selection_the_writer_could_not_represent_is_refused_at_planning_before_any_write
  Scenario: Until timing-aware backup exists a timing-dependent scope is never exported, reported or reclaimed as a complete backup
    Given a song that holds timing knowledge, in an editable setlist, an active published build or an older published build
    When a complete backup, a coverage report, an archive-and-delete or a library edit concerns it
    Then the guard is bound to the resolved export source and refuses at planning, confirmation, before the first write and in the store, no archive, verified receipt or removal offer is produced, no legacy receipt reports it fully backed up, archival is refused, a library edit cannot worsen its backup scope, and timing-independent full and performance backups behave exactly as in V4.3

  @status:implemented @spec:A118 @adr:0043 @adr:0036 @test:tests.test_store_timing_admission.ViabilityAdmissionTests.test_a_setlist_larger_than_one_archive_never_blocks_a_song_that_is_recoverable_on_its_own
  Scenario: An editable setlist is not an indivisible admission scope
    Given two songs that are each recoverable on their own in a setlist whose combined closure exceeds one archive
    When timing knowledge is retained for one song
    Then it is accepted while that song stays independently recoverable, and a change that makes one song newly unrecoverable is refused

  @status:implemented @spec:A118 @adr:0043 @adr:0036 @test:tests.test_store_timing_integrity.SameProcessCorruptionTests.test_corruption_that_keeps_the_size_is_seen_by_the_next_recovery_in_the_same_process @test:tests.test_store_timing_integrity.SameProcessCorruptionTests.test_a_missing_retained_document_refuses_collection_repeatedly_and_after_restart @test:tests.test_store_timing_integrity.RelationshipTests.test_a_digest_recorded_under_two_incompatible_kinds_fails_closed @test:tests.test_store_timing_integrity.RelationshipTests.test_an_observation_record_that_does_not_match_its_document_run_identity @test:tests.test_store_timing_integrity.RelationshipTests.test_a_candidate_record_whose_lineage_disagrees_with_its_document @test:tests.test_store_timing_integrity.RelationshipTests.test_an_approved_revision_whose_document_names_another_profile @test:tests.test_store_timing_integrity.RelationshipTests.test_a_working_association_that_does_not_fit_its_candidate @test:tests.test_store_timing_integrity.RelationshipTests.test_an_unknown_schema_in_a_retained_document_refuses_collection_and_preserves_it
  Scenario: Retained timing documents and their relationships are re-verified from their bytes before any collection
    Given retained timing documents whose bytes or catalog relationships were damaged, including a size-preserving corruption in the same process
    When recovery runs repeatedly, with and without a restart
    Then each finding is reported as TIMING_DOCUMENT_INVALID, all collection is refused, nothing is repaired, replaced or removed and every byte is preserved

  @status:implemented @spec:A117 @adr:0043 @adr:0040 @test:tests.test_store_timing_candidate_lifecycle.CurrentVersusHistoryTests.test_discarding_the_latest_keeps_the_older_as_history_and_does_not_make_it_current @test:tests.test_store_timing_candidate_lifecycle.CurrentVersusHistoryTests.test_attempting_approval_after_discarding_the_current_candidate_is_a_domain_refusal_not_an_exception @test:tests.test_store_timing_candidate_lifecycle.CurrentVersusHistoryTests.test_a_new_valid_working_candidate_is_established_explicitly_and_is_then_approvable @test:tests.test_store_timing_candidate_lifecycle.CurrentVersusHistoryTests.test_reset_removes_working_knowledge_and_keeps_approved_revisions @test:tests.test_store_timing_candidate_lifecycle.CurrentVersusHistoryTests.test_history_and_current_survive_a_restart_and_recovery @test:tests.test_store_timing_candidate_lifecycle.ApprovalGuardTests.test_malformed_requests_are_domain_refusals_never_python_exceptions @test:tests.test_store_timing_candidate_lifecycle.ApprovalGuardTests.test_an_incomplete_stored_association_is_refused_with_a_stable_code @test:tests.test_store_timing_candidate_lifecycle.ApprovalGuardTests.test_p0_remains_optional_and_whole_song_approval_works
  Scenario: Retained candidate history is distinct from the one current approvable candidate
    Given a song with several retained candidate versions
    When the current candidate is discarded, or an approval is attempted with a stale, incomplete or malformed request
    Then no older candidate becomes approvable without a new explicit complete association, approval validates every precondition before constructing any document, and refusals are stable domain codes

  @status:implemented @spec:A118 @adr:0043 @adr:0036 @test:tests.test_store_timing_transaction_evidence.UnreadableEvidenceTests.test_a_malformed_intent_blocks_every_timing_mutation_and_is_preserved @test:tests.test_store_timing_transaction_evidence.UnreadableEvidenceTests.test_an_intent_of_an_unknown_format_blocks_every_timing_mutation @test:tests.test_store_timing_transaction_evidence.UnreadableEvidenceTests.test_an_unreadable_file_blocks_every_timing_mutation @test:tests.test_store_timing_transaction_evidence.UnreadableEvidenceTests.test_unreadable_evidence_added_while_the_store_is_open_is_noticed_without_a_decoded_intent @test:tests.test_store_timing_transaction_evidence.UnreadableEvidenceTests.test_the_enablement_is_refused_too @test:tests.test_store_timing_transaction_evidence.UnresolvedAndUncertainEvidenceTests.test_a_valid_unresolved_timing_intent_blocks_until_recovery_resolves_it @test:tests.test_store_timing_transaction_evidence.UnresolvedAndUncertainEvidenceTests.test_an_uncertain_catalog_commit_blocks_every_timing_mutation_until_reconciled @test:tests.test_store_timing_transaction_evidence.UnresolvedAndUncertainEvidenceTests.test_a_timing_intent_under_a_format_1_catalog_is_not_an_ordinary_legacy_transaction @test:tests.test_store_timing_transaction_evidence.UnresolvedAndUncertainEvidenceTests.test_a_mutation_succeeds_after_the_unreadable_evidence_is_legitimately_reconciled
  Scenario: Unknown transaction evidence is never read as the absence of a transaction
    Given unreadable, malformed, unknown-format, unresolved or uncertain transaction evidence
    When any timing mutation, including the enablement, is attempted
    Then it is refused, nothing is advanced, resolved or deleted, and it succeeds after the existing recovery or reconciliation resolves the evidence

  @status:planned @spec:A117 @adr:0040 @adr:0036
  Scenario: Candidate profiles and approved revisions are separate and a candidate never reaches a performance
    Given a song with retained observations, an evolving candidate and an approved revision
    When a performance is published and the candidate is evolved by a later observation run
    Then the published performance pins only the approved revision, the candidate is distinguishable in every view and nothing promotes it without an explicit approval

  @status:implemented @spec:A117 @adr:0040 @adr:0036 @test:tests.test_timing_association_immutability.IdentityAndImmutabilityTests.test_approving_another_revision_changes_no_byte_of_an_existing_build_and_a_new_build_pins_the_new_one
  Scenario: Approval creates an immutable revision and changes nothing else
    Given an active published performance and a candidate the operator reviewed while playback was stopped
    When the candidate is approved as a new revision
    Then the earlier approved revisions and the active and previous builds are byte-identical, no audio is regenerated or duplicated and nothing is activated

  @status:implemented @spec:A117 @adr:0040 @adr:0036 @test:tests.test_timing_association_immutability.IdentityAndImmutabilityTests.test_approving_another_revision_changes_no_byte_of_an_existing_build_and_a_new_build_pins_the_new_one @test:tests.test_timing_association_immutability.IdentityAndImmutabilityTests.test_identical_audio_is_stored_once_whatever_the_number_of_builds_and_pins
  Scenario: A new publication pins the new revision and reuses every unchanged audio asset
    Given an approved revision newer than the one a published build pins
    When the operator publishes a new performance that pins it and later activates it as a separate step
    Then the new build names the revision by identity and digest, every unchanged audio object is stored once and the earlier build still pins its own revision

  @status:implemented @spec:A118 @adr:0040 @adr:0036 @test:tests.test_store_timing_pin_retention.RootTests.test_every_retained_build_protects_its_pins_not_only_the_active_and_previous @test:tests.test_store_timing_pin_retention.RootTests.test_a_pending_publication_protects_both_documents @test:tests.test_store_timing_pin_retention.CorruptEvidenceTests.test_a_corrupt_build_file_protects_its_pins_and_blocks_collection @test:tests.test_store_timing_pin_retention.CorruptEvidenceTests.test_a_missing_pinned_document_is_not_an_absent_root
  Scenario: Approved revisions pinned by any retained build are retention roots
    Given approved revisions pinned by a published inactive build, the active build, the previous build and a pending transaction
    When garbage collection, recovery and storage pressure run
    Then every such revision and its document survive and an unreadable timing root aborts collection instead of being read as absent

  @status:planned @spec:A118 @adr:0040 @adr:0020
  Scenario: Nothing in PERFORMANCE persists learning or live timing state
    Given the appliance in PERFORMANCE with an approved profile pinned by the active build
    When a timing write is attempted, and a restart follows
    Then the write is refused with a stable code, no tempo estimate, beat phase, confidence, correction or candidate selection survives, and the restart begins silent

  @status:planned @spec:A118 @adr:0040 @adr:0020
  Scenario: A cancelled or interrupted observation run leaves nothing behind
    Given a rehearsal observation run that is cancelled, and another that is interrupted by power loss before the operator stops it
    When the store is opened again
    Then no partial observation, candidate change or raw audio exists and the previous committed timing state is intact

  @status:planned @spec:A117 @adr:0043 @adr:0036
  Scenario: A library with no timing data is byte-identical in every release
    Given a library with no timing data written by the V4.3 release
    When it is read, modified and published by the timing-capable release
    Then every document stays persistence format 1, no document is rewritten for the sake of timing and no migration runs

  @status:planned @spec:A117 @adr:0043 @adr:0036
  Scenario: The format transition is an explicit durable atomic catalog replacement
    Given a format 1 store with nothing pending and the operator's explicit, confirmed authorisation to enable timing storage
    When the transition is killed at every boundary, including the catalog rename and the directory sync
    Then the store is either the complete format 1 store or the complete format 2 store with an empty timing section, musical content, builds and selection are unchanged, recovery is idempotent and no audio starts

  @status:planned @spec:A117 @adr:0043 @adr:0036
  Scenario: Timing documents are store-independent, integer-only and verifiable by digest
    Given an approved profile revision written on one store
    When its canonical bytes are hashed on another platform and restored into a clean instance
    Then the digest is identical, the document holds no local identity, no floating point value and no beat phase field, and a tampered byte is detected

  @status:planned @spec:A117 @adr:0043 @adr:0036
  Scenario: An older release refuses a timing-bearing store explicitly and changes nothing
    Given a format 2 store with timing data and a reader that understands only format 1
    When the older reader opens it
    Then it reports an update-required refusal, the V1 USB workflow is unaffected and no file is read-modified, rewritten, collected or deleted

  @status:planned @spec:A117 @adr:0043 @adr:0036
  Scenario: Unknown or newer timing content is refused whole and never partly interpreted
    Given timing documents and catalog records with an unknown key, an unknown value, a newer schema or an oversized body
    When the store is opened and collection is requested
    Then each is refused with a stable code, its object is protected, dependent builds are not ready and collection removes nothing

  @status:planned @spec:A118 @adr:0043 @adr:0036
  Scenario: Observations and candidates are bounded and an over-bound commit is refused
    Given a song at its retained observation bound and a candidate at its version bound
    When another observation or candidate version is committed
    Then the commit is refused with a reason and a way forward, nothing is deleted to make room and storage does not grow

  @status:planned @spec:A118 @adr:0043 @adr:0036
  Scenario: Storage pressure never removes approved, pinned, candidate or observation data
    Given timing documents in the timing category and a store at the LOW and then the CRITICAL threshold
    When automatic collection and a new timing commit are attempted
    Then only objects no root names are collected, a new commit that cannot be admitted is refused with the existing reason, and the 85 % and 95 % thresholds and the reserve are unchanged

  @status:planned @spec:A118 @adr:0043 @adr:0036
  Scenario: Timing material is accounted and shown per song and per profile
    Given retained observations, candidates and approved revisions for several songs, some pinned by published builds
    When the storage view and the reclamation review are read
    Then timing bytes are accounted in their category, each song shows observations, candidate versions and revisions with pinned, retired and backed-up state in musical terms, and removal of working data is an explicit revalidated operator action

  @status:implemented @spec:A118 @adr:0043 @adr:0036 @test:tests.test_store_timing_pin_retention.SurvivalTests.test_a_pinned_revision_survives_retirement_working_data_reset_and_recovery @test:tests.test_store_timing_pin_retention.SurvivalTests.test_working_data_of_the_same_song_is_collected_while_the_pinned_documents_stay
  Scenario: Retiring or resetting timing never removes a pinned approved revision
    Given an approved revision pinned by a retained build and unpinned working data
    When the operator retires the revision and resets learned timing with confirmation
    Then the pinned revision stays retained and selectable by its build and only working data is removed

  @status:hardware @spec:A118 @spec:A21 @spec:A22 @adr:0043
  Scenario: Power loss and ENOSPC during a timing commit on the appliance SSD (NOT RUN)
    Given the OptiPlex SSD and an operator-run fault injection during an observation, an approval and a publication that pins a revision
    When power is removed and the disk is filled at each step
    Then the store reopens at the old or the new committed state with no partial timing data and no loss of an approved revision


  # ---- Dual-SSD storage domains (ADR 0044; owner decisions D01 to D10, 2026-12-28; remediation of the PR 34 review). Implemented scenarios are SIMULATED (fake
  # ---- probes, fake readings, a fake provisioning adapter) and say so; the appliance scenario is hardware with a dated, partial record; promotion is planned.

  @status:implemented @spec:A128 @adr:0044 @adr:0020 @test:tests.test_storage_domains.SingleSsdTests.test_a_single_ssd_installation_has_no_creative_domain_and_is_unchanged @test:tests.test_storage_domains.SingleSsdTests.test_the_performance_reserve_and_policy_are_the_existing_ones @test:tests.test_storage_domains.SettingsTests.test_a_missing_or_empty_file_means_a_single_ssd_installation @test:tests.test_storage_domains.SettingsTests.test_the_deployed_runtime_configuration_gains_no_storage_setting_and_old_files_still_load
  Scenario: An installation without creative storage is unchanged and has no creative domain (simulated)
    Given no /etc/cue/storage.yaml
    When storage is summarised and work is admitted
    Then performance storage behaves as before, creative storage is not configured rather than empty, creative requests refuse with a stable code, and the deployed runtime configuration gains no storage setting

  @status:implemented @spec:A128 @adr:0044 @adr:0020 @test:tests.test_storage_domains.SingleSsdTests.test_no_automatic_fallback_to_primary_storage_exists @test:tests.test_storage_domains.ReservationLifecycleTests.test_an_absent_optional_ssd_is_not_a_configuration_change @test:tests.test_storage_domains.ReservationLifecycleTests.test_an_independent_creative_domain_never_uses_the_performance_ledger_even_when_absent @test:tests.test_storage_domains.ReservationLifecycleTests.test_shared_storage_is_an_explicit_stable_configuration_not_a_fallback
  Scenario: Automatic fallback from creative to primary storage never happens (simulated)
    Given creative storage that is absent, unsafe or full
    When creative-only categories are requested of either domain
    Then creative requests refuse, requests of the performance domain for creative-only categories are refused as not belonging there, nothing is reserved on the primary filesystem, and an absent optional disk is not a configuration change

  @status:implemented @spec:A128 @adr:0044 @adr:0020 @test:tests.test_storage_domains.BothDomainsTests.test_both_domains_are_available_and_measured_independently @test:tests.test_storage_domains.BothDomainsTests.test_independent_thresholds_85_and_95 @test:tests.test_storage_domains.BothDomainsTests.test_the_creative_reserve_is_independent_and_criticality_is_reserve_first @test:tests.test_storage_domains.BothDomainsTests.test_there_is_no_combined_percentage_anywhere @test:tests.test_storage_domains.DefaultsTests.test_default_creative_reserve_is_ten_gib_and_other_ceilings_are_unchanged @test:tests.test_storage_domains.DefaultsTests.test_every_default_category_has_exactly_one_home_except_temporary_and_retained_drafts
  Scenario: Both storage domains are measured, warned and reserved independently (simulated)
    Given performance and creative filesystems of different capacity and use
    When health is evaluated
    Then each has its own capacity, reserve, 85 and 95 percent thresholds with reserve-first criticality, no combined percentage exists, and the creative reserve defaults to 10 GiB without relaxing any accepted ceiling

  @status:implemented @spec:A128 @adr:0044 @adr:0020 @test:tests.test_storage_domains.BothDomainsTests.test_a_staging_category_must_belong_to_the_domain_too @test:tests.test_storage_domains.BothDomainsTests.test_admit_many_reserves_every_filesystem_or_none @test:tests.test_storage_domains.BothDomainsTests.test_categories_belong_to_their_domain @test:tests.test_storage_domains.BothDomainsTests.test_free_space_in_one_domain_never_satisfies_the_other @test:tests.test_storage_domains.BothDomainsTests.test_performance_storage_full_does_not_affect_creative_admission_or_state @test:tests.test_storage_domains.BothDomainsTests.test_reservations_are_independent_per_filesystem @test:tests.test_storage_domains.ReservationLifecycleTests.test_a_domain_change_between_admissions_of_one_request_cannot_misroute_the_rollback @test:tests.test_storage_domains.ReservationLifecycleTests.test_a_failed_multi_domain_admission_leaves_nothing_and_a_successful_one_keeps_each_authority @test:tests.test_storage_domains.ReservationLifecycleTests.test_an_exception_during_multi_domain_admission_releases_what_was_acquired
  Scenario: A request is admitted against the filesystem its allocations land on (simulated)
    Given one nearly full domain and one with free space
    When work is admitted, and a cross-domain operation reserves both
    Then free space in one domain never satisfies the other, categories are refused outside their domain including staging categories, and a cross-domain reservation takes every filesystem or none, also when an exception interrupts it

  @status:implemented @spec:A128 @adr:0044 @test:tests.test_storage_domains.AbsenceAndSafetyTests.test_absent_at_startup_is_unavailable_not_zero_and_never_measured_from_the_primary_filesystem @test:tests.test_storage_domains.AbsenceAndSafetyTests.test_even_a_direct_use_of_the_creative_ledger_cannot_admit_without_a_valid_reading @test:tests.test_storage_domains.AbsenceAndSafetyTests.test_missing_directory_is_absent @test:tests.test_storage_domains.IsolationTests.test_nothing_on_the_playback_path_imports_the_storage_domains @test:tests.test_storage_domains.IsolationTests.test_the_module_does_no_writes
  Scenario: Performance operates normally when creative storage is absent at startup (simulated)
    Given a configured creative directory whose filesystem is not mounted
    When storage is collected
    Then creative storage is unavailable rather than zero percent used, the primary filesystem is never read as creative capacity even through the creative ledger, and performance admission is unaffected

  @status:implemented @spec:A128 @adr:0044 @adr:0020 @test:tests.test_storage_domains.IdentityBoundMeasurementTests.test_a_delayed_measurement_from_a_previous_mount_never_restores_state_or_capacity @test:tests.test_storage_domains.IdentityBoundMeasurementTests.test_a_reading_is_the_capacity_of_the_identified_filesystem @test:tests.test_storage_domains.IdentityBoundMeasurementTests.test_mounting_an_unexpected_filesystem_is_unsafe_and_its_capacity_never_published @test:tests.test_storage_domains.IdentityBoundMeasurementTests.test_simultaneous_collection_and_admission_stay_consistent @test:tests.test_storage_domains.IdentityBoundMeasurementTests.test_substitution_during_the_measurement_publishes_nothing @test:tests.test_storage_domains.IdentityBoundMeasurementTests.test_the_performance_filesystem_changing_during_a_pass_is_not_trusted @test:tests.test_storage_domains.IdentityBoundMeasurementTests.test_the_reviewers_failure_unmount_between_identification_and_measurement @test:tests.test_storage_domains.IdentityBoundMeasurementTests.test_transitions_unavailable_available_unavailable_and_remount_of_the_expected_filesystem @test:tests.test_storage_domains.IdentityBoundMeasurementTests.test_unknown_primary_identity_never_lets_creative_be_assumed_independent @test:tests.test_storage_domains.AbsenceAndSafetyTests.test_a_present_but_unreadable_directory_is_unsafe_not_absent @test:tests.test_storage_domains.AbsenceAndSafetyTests.test_a_substituted_filesystem_is_refused @test:tests.test_storage_domains.AbsenceAndSafetyTests.test_an_implausible_reading_is_not_published @test:tests.test_storage_domains.AbsenceAndSafetyTests.test_stale_or_failed_measurements_are_unknown_never_healthy
  Scenario: A capacity reading is bound to the filesystem identity that was measured (simulated; reproduces the PR 34 review finding F02)
    Given creative storage identified as available
    When it is unmounted before or substituted during the measurement, the primary identity is unknown, a collector is delayed, or collection and admission run together
    Then no reading of another filesystem is ever published as creative capacity, state and reading change together and in measurement order, creative admission refuses, performance is unaffected, and no reservation is lost or leaked

  @status:implemented @spec:A128 @adr:0044 @test:tests.test_storage_domains.AbsenceAndSafetyTests.test_case_of_the_uuid_does_not_matter @test:tests.test_storage_domains.AbsenceAndSafetyTests.test_unknowable_identity_and_non_mount_are_unsafe @test:tests.test_storage_domains.SettingsTests.test_a_valid_creative_section @test:tests.test_storage_domains.SettingsTests.test_invalid_sections_are_refused @test:tests.test_storage_domains.SettingsTests.test_the_creative_directory_must_not_overlap_other_directories
  Scenario: An unexpected, unidentified or substituted filesystem at the creative path is refused (simulated)
    Given a different filesystem, an unknowable identity, or a plain directory at the creative path
    When the domain is assessed
    Then it is unsafe, its capacity is never published, and configuration accepts only a validated filesystem UUID and no device name or capacity

  @status:implemented @spec:A128 @adr:0044 @adr:0020 @test:tests.test_storage_domains.ReservationLifecycleTests.test_a_reservation_survives_a_substituted_filesystem @test:tests.test_storage_domains.ReservationLifecycleTests.test_a_reservation_survives_an_unmount_and_settles_on_its_own_ledger @test:tests.test_storage_domains.ReservationLifecycleTests.test_a_reservation_survives_remount_and_commits_afterwards @test:tests.test_storage_domains.ReservationLifecycleTests.test_an_unknown_residue_stays_conservative_and_requires_reconciliation @test:tests.test_storage_domains.ReservationLifecycleTests.test_expand_recheck_and_commit_use_the_originating_ledger @test:tests.test_storage_domains.ReservationLifecycleTests.test_reservation_handles_expose_no_ledger_to_callers_by_repr_or_equality @test:tests.test_storage_domains.ReservationLifecycleTests.test_shared_storage_is_an_explicit_stable_configuration_not_a_fallback @test:tests.test_storage_domains.ReservationLifecycleTests.test_tokens_collide_across_ledgers_but_reservations_never_do
  Scenario: A reservation stays with the accounting authority that created it (simulated; reproduces the PR 34 review finding F03)
    Given a reservation on creative storage
    When the filesystem is unmounted, remounted or substituted, or tokens of different ledgers collide
    Then the reservation neither disappears nor migrates, settles on its originating ledger even while the filesystem is unavailable, unknown residue is accounted conservatively and requires reconciliation, and shared storage is a stable explicit configuration rather than a fallback

  @status:implemented @spec:A128 @adr:0044 @adr:0020 @adr:0036 @test:tests.test_storage_domains.CategoryPolicyTests.test_a_new_category_registers_without_a_second_ledger @test:tests.test_storage_domains.CategoryPolicyTests.test_a_registered_but_unplaced_category_is_refused_everywhere @test:tests.test_storage_domains.CategoryPolicyTests.test_an_authority_that_does_not_register_a_placed_category_is_refused_at_construction @test:tests.test_storage_domains.CategoryPolicyTests.test_ownership_semantics_are_those_of_the_registered_policy @test:tests.test_storage_domains.CategoryPolicyTests.test_paths_that_share_one_filesystem_do_not_duplicate_capacity_or_reservations @test:tests.test_storage_domains.CategoryPolicyTests.test_preferred_placement_is_distinct_from_physical_residence @test:tests.test_storage_domains.CategoryPolicyTests.test_registered_ceilings_are_preserved_in_the_creative_authority @test:tests.test_storage_domains.CategoryPolicyTests.test_retained_creative_material_on_primary_is_accounted_and_manageable_there @test:tests.test_storage_domains.CategoryPolicyTests.test_the_performance_authority_can_be_the_existing_shared_storage_without_a_second_ledger @test:tests.test_storage_domains.CategoryPolicyTests.test_the_usb_cache_limits_are_unchanged_on_the_performance_authority @test:tests.test_storage_domains.RetentionOwnershipTests.test_existing_ownership_of_every_category_is_unchanged_and_nothing_is_ever_deleted_here
  Scenario: The registered category policy is preserved and each filesystem has one accounting authority (simulated; reproduces the PR 34 review finding F04)
    Given registered category and item ceilings, retained creative material on primary storage and a future category
    When work is admitted in either domain
    Then ceilings and ownership are exactly as registered, retained material on primary is accounted there and may be maintained but not newly directed there, instruments and models never spill onto primary storage, a new category registers without a second ledger, and the performance authority can be the existing shared store authority

  @status:implemented @spec:A128 @adr:0044 @test:tests.test_storage_domains.InternalSsdExclusionTests.test_a_sata_ssd_labelled_cue_creative_is_never_an_import_source @test:tests.test_storage_domains.InternalSsdExclusionTests.test_an_unmounted_internal_ssd_with_an_lvm_signature_is_also_refused @test:tests.test_storage_domains.InternalSsdExclusionTests.test_internal_disks_are_refused_by_media_preparation
  Scenario: Neither internal SSD can be an import source, export target or preparation target (simulated)
    Given an internal SATA SSD carrying a creative filesystem or an old LVM signature
    When removable-media discovery and preparation eligibility are evaluated
    Then it is never a setlist source and every preparation is refused with internal-disk and system-protection reasons

  @status:implemented @spec:A129 @adr:0044 @test:tests.test_storage_provisioning.RefusalBeforeAnyChange.test_a_conflicting_mount_at_the_mount_point_refuses @test:tests.test_storage_provisioning.RefusalBeforeAnyChange.test_a_label_on_another_device_refuses @test:tests.test_storage_provisioning.RefusalBeforeAnyChange.test_a_mounted_target_refuses @test:tests.test_storage_provisioning.RefusalBeforeAnyChange.test_a_non_empty_underlying_mount_point_refuses @test:tests.test_storage_provisioning.RefusalBeforeAnyChange.test_a_symbolic_link_component_or_mount_point_refuses @test:tests.test_storage_provisioning.RefusalBeforeAnyChange.test_a_system_backing_device_refuses @test:tests.test_storage_provisioning.RefusalBeforeAnyChange.test_ambiguous_or_unavailable_identity_refuses @test:tests.test_storage_provisioning.RefusalBeforeAnyChange.test_an_invalid_current_fstab_refuses @test:tests.test_storage_provisioning.RefusalBeforeAnyChange.test_an_unreadable_mount_point_or_unreadable_fact_refuses @test:tests.test_storage_provisioning.RefusalBeforeAnyChange.test_apply_needs_root_and_a_complete_identity @test:tests.test_storage_provisioning.RefusalBeforeAnyChange.test_check_only_mode_performs_no_mutation_at_all @test:tests.test_storage_provisioning.RefusalBeforeAnyChange.test_conflicting_fstab_entries_refuse @test:tests.test_storage_provisioning.RefusalBeforeAnyChange.test_holders_refuse @test:tests.test_storage_provisioning.RefusalBeforeAnyChange.test_missing_commands_or_service_account_refuse @test:tests.test_storage_provisioning.RefusalBeforeAnyChange.test_swap_use_refuses @test:tests.test_storage_provisioning.RefusalBeforeAnyChange.test_system_facts_that_cannot_be_established_refuse @test:tests.test_storage_provisioning.RefusalBeforeAnyChange.test_the_planned_fstab_is_validated_before_the_disk_is_touched @test:tests.test_storage_provisioning.RefusalBeforeAnyChange.test_the_primary_disk_can_never_be_selected @test:tests.test_storage_provisioning.RefusalBeforeAnyChange.test_the_target_identity_changing_after_discovery_refuses_before_wiping @test:tests.test_storage_provisioning.ExistingProvisioning.test_a_correct_provisioning_is_reported_as_such_and_nothing_changes @test:tests.test_storage_provisioning.ExistingProvisioning.test_a_labelled_but_unidentifiable_partition_is_not_touched @test:tests.test_storage_provisioning.ExistingProvisioning.test_an_existing_creative_filesystem_is_never_reformatted @test:tests.test_storage_provisioning.ExistingProvisioning.test_findings_are_reported_and_the_check_exits_non_zero @test:tests.test_storage_provisioning.ExistingProvisioning.test_repair_fixes_configuration_without_any_destructive_step @test:tests.test_storage_provisioning.ExistingProvisioning.test_repair_refuses_when_something_else_is_mounted_at_the_mount_point @test:tests.test_storage_provisioning.ExistingProvisioning.test_repair_replaces_duplicate_and_conflicting_entries_and_keeps_unrelated_lines @test:tests.test_storage_provisioning.ExistingProvisioning.test_repair_without_an_existing_filesystem_refuses @test:tests.test_storage_provisioning.CorrectProvisioning.test_a_failure_after_formatting_is_described_and_repair_completes_it_without_erasing @test:tests.test_storage_provisioning.CorrectProvisioning.test_a_failure_while_writing_fstab_leaves_the_original_fstab @test:tests.test_storage_provisioning.CorrectProvisioning.test_a_service_restart_during_provisioning_is_reported_as_a_failure @test:tests.test_storage_provisioning.CorrectProvisioning.test_a_stacked_mount_is_refused @test:tests.test_storage_provisioning.CorrectProvisioning.test_an_unexpected_mounted_filesystem_receives_no_ownership_or_directory_change @test:tests.test_storage_provisioning.CorrectProvisioning.test_every_read_and_check_precedes_the_first_mutation_and_the_target_is_revalidated @test:tests.test_storage_provisioning.CorrectProvisioning.test_it_reports_without_printing_the_serial_and_leaves_the_service_alone @test:tests.test_storage_provisioning.CorrectProvisioning.test_only_the_target_disk_is_wiped_and_the_primary_is_untouched @test:tests.test_storage_provisioning.CorrectProvisioning.test_operations_follow_the_intended_order @test:tests.test_storage_provisioning.CorrectProvisioning.test_the_new_filesystem_has_the_planned_identity_and_the_fstab_one_correct_entry @test:tests.test_storage_provisioning.CorrectProvisioning.test_wiping_failure_leaves_fstab_and_primary_alone @test:tests.test_storage_provisioning.RealAdapterPieces.test_configure_root_refuses_a_symbolic_link @test:tests.test_storage_provisioning.RealAdapterPieces.test_configure_root_refuses_an_unexpected_device_and_changes_nothing @test:tests.test_storage_provisioning.RealAdapterPieces.test_inspect_path_reports_symlink_components_entries_and_missing_paths @test:tests.test_storage_provisioning.RealAdapterPieces.test_resolve_spec_never_resolves_non_dev_paths_and_unknown_specs @test:tests.test_storage_provisioning.FstabText.test_new_text_keeps_unrelated_lines_and_has_exactly_one_entry @test:tests.test_storage_provisioning.ToolSurface.test_main_runs_against_the_given_adapter_and_returns_its_code @test:tests.test_storage_provisioning.ToolSurface.test_the_fstab_options_keep_nofail_and_bounded_timeouts_and_no_service_dependency @test:tests.test_storage_provisioning.ToolSurface.test_the_old_shell_script_is_gone @test:tests.test_storage_provisioning.ToolSurface.test_the_tool_has_no_embedded_serial_device_name_or_service_control @test:tests.test_storage_provisioning.ToolSurface.test_there_is_no_reformat_option_anywhere @test:tests.test_storage_provisioning.DiagnosticTests.test_the_diagnostic_reports_the_domains_read_only_and_refuses_invalid_settings
  Scenario: Provisioning refuses every unsafe or unknown fact before any destructive step and follows the intended order (simulated adapter; no real disk)
    Given a simulated appliance with the candidate disk
    When provisioning is checked or applied under each unsafe condition, and under a correct one
    Then every conflict, mounted target, swap or holder, system backing device, ambiguous identity, changed identity, conflicting fstab entry or mount point state refuses with no destructive call, an existing CUE-CREATIVE filesystem is never reformatted, an unexpected mounted filesystem receives no ownership or directory change, and a correct run follows read, validate, prepare, revalidate, wipe, format, configure, mount, verify, configure and check

  @status:implemented @spec:A129 @adr:0044 @test:tests.test_storage_provisioning.PhysicalIdentityAtEveryDestructiveStage.test_a_change_after_discovery_stops_before_the_first_destructive_command @test:tests.test_storage_provisioning.PhysicalIdentityAtEveryDestructiveStage.test_a_change_after_partitioning_stops_before_mkfs @test:tests.test_storage_provisioning.PhysicalIdentityAtEveryDestructiveStage.test_a_change_after_signature_removal_stops_before_partitioning @test:tests.test_storage_provisioning.PhysicalIdentityAtEveryDestructiveStage.test_a_changed_capacity_model_or_topology_is_refused @test:tests.test_storage_provisioning.PhysicalIdentityAtEveryDestructiveStage.test_a_filesystem_appearing_on_the_target_is_refused @test:tests.test_storage_provisioning.PhysicalIdentityAtEveryDestructiveStage.test_a_new_partition_that_belongs_to_another_disk_is_refused @test:tests.test_storage_provisioning.PhysicalIdentityAtEveryDestructiveStage.test_a_partition_appearing_unexpectedly_is_refused @test:tests.test_storage_provisioning.PhysicalIdentityAtEveryDestructiveStage.test_a_partition_that_changes_disks_after_mkfs_is_never_reported_as_valid @test:tests.test_storage_provisioning.PhysicalIdentityAtEveryDestructiveStage.test_device_number_reuse_by_a_different_disk_is_refused_at_every_stage @test:tests.test_storage_provisioning.PhysicalIdentityAtEveryDestructiveStage.test_every_destructive_call_targets_only_the_authorised_disk @test:tests.test_storage_provisioning.PhysicalIdentityAtEveryDestructiveStage.test_expected_changes_made_by_provisioning_itself_are_accepted @test:tests.test_storage_provisioning.PhysicalIdentityAtEveryDestructiveStage.test_the_reviewer_reproduction_serial_changed_between_partitioning_and_mkfs @test:tests.test_storage_provisioning.PhysicalIdentityAtEveryDestructiveStage.test_the_serial_disappearing_entirely_is_refused @test:tests.test_storage_provisioning.PhysicalIdentityAtEveryDestructiveStage.test_the_target_becoming_mounted_between_stages_is_refused @test:tests.test_storage_provisioning.ExistingFilesystemsAreNeverErased.test_a_filesystem_appearing_on_the_whole_disk_after_discovery_stops_everything @test:tests.test_storage_provisioning.ExistingFilesystemsAreNeverErased.test_a_filesystem_directly_on_the_whole_disk_is_preserved @test:tests.test_storage_provisioning.ExistingFilesystemsAreNeverErased.test_a_labelled_filesystem_in_a_nested_layout_is_preserved @test:tests.test_storage_provisioning.ExistingFilesystemsAreNeverErased.test_a_labelled_partition_that_is_not_ext4_is_preserved @test:tests.test_storage_provisioning.ExistingFilesystemsAreNeverErased.test_an_existing_partition_based_filesystem_is_preserved @test:tests.test_storage_provisioning.ExistingFilesystemsAreNeverErased.test_the_label_is_recognised_whatever_its_case @test:tests.test_storage_provisioning.ExistingFilesystemsAreNeverErased.test_two_labelled_partitions_are_preserved @test:tests.test_storage_provisioning.FailureStageReporting.test_a_configuration_failure_after_a_verified_filesystem_stays_repairable @test:tests.test_storage_provisioning.FailureStageReporting.test_a_failure_before_any_change_says_so @test:tests.test_storage_provisioning.FailureStageReporting.test_a_failure_before_mkfs_is_not_reported_as_formatted @test:tests.test_storage_provisioning.FailureStageReporting.test_a_failure_during_mkfs_offers_no_invalid_repair_path @test:tests.test_storage_provisioning.FailureStageReporting.test_a_failure_during_signature_removal_is_not_reported_as_formatted @test:tests.test_storage_provisioning.FailureStageReporting.test_a_final_verification_failure_is_reported_as_such @test:tests.test_storage_provisioning.FailureStageReporting.test_an_unverifiable_filesystem_after_mkfs_is_not_reported_as_valid @test:tests.test_storage_provisioning.FailureStageReporting.test_repair_checks_the_physical_identity_first @test:tests.test_storage_provisioning.PartitionIdentityImmediatelyBeforeMkfs.test_a_protected_filesystem_appears_on_the_partition @test:tests.test_storage_provisioning.PartitionIdentityImmediatelyBeforeMkfs.test_an_additional_partition_appears @test:tests.test_storage_provisioning.PartitionIdentityImmediatelyBeforeMkfs.test_legitimate_provisioning_calls_mkfs_exactly_once_on_the_validated_partition @test:tests.test_storage_provisioning.PartitionIdentityImmediatelyBeforeMkfs.test_the_device_path_now_belongs_to_a_different_partition @test:tests.test_storage_provisioning.PartitionIdentityImmediatelyBeforeMkfs.test_the_expected_partition_disappears_after_discovery @test:tests.test_storage_provisioning.PartitionIdentityImmediatelyBeforeMkfs.test_the_expected_partition_is_replaced_by_one_with_another_device_number @test:tests.test_storage_provisioning.PartitionIdentityImmediatelyBeforeMkfs.test_the_partition_backing_cannot_be_established @test:tests.test_storage_provisioning.PartitionIdentityImmediatelyBeforeMkfs.test_the_partition_becomes_mounted_swap_or_held @test:tests.test_storage_provisioning.PartitionIdentityImmediatelyBeforeMkfs.test_the_partition_device_identity_is_unknown @test:tests.test_storage_provisioning.PartitionIdentityImmediatelyBeforeMkfs.test_the_partition_moves_to_another_disk_in_the_listing @test:tests.test_storage_provisioning.PartitionIdentityImmediatelyBeforeMkfs.test_the_reviewer_reproduction_the_partition_association_changes_right_after_discovery
  Scenario: Provisioning keeps the authorised physical disk through every destructive stage, never erases an existing CUE-CREATIVE filesystem in any layout, and reports the stages that really completed (simulated adapter; no real disk)
    Given a simulated appliance whose disk identity, partitions or filesystem labels change at a chosen stage
    When provisioning is applied
    Then a changed or unknown serial, model, size, topology or device number, a partition on another disk, an unexpected partition, a mounted or labelled target, or an existing CUE-CREATIVE filesystem on a whole disk, partition or nested layout stops it with no further destructive call and no success report, legitimate partition and signature changes are accepted, the filesystem is called valid only after it is verified, and repair is offered only when it can work

  @status:implemented @spec:A128 @adr:0044 @adr:0020 @test:tests.test_storage_domains.AdmissionLinearisationTests.test_a_concurrent_collector_refresh_and_admission_are_linearised_by_a_barrier @test:tests.test_storage_domains.AdmissionLinearisationTests.test_a_multi_domain_admission_interrupted_by_a_state_change_releases_everything @test:tests.test_storage_domains.AdmissionLinearisationTests.test_a_multi_domain_admission_is_rolled_back_on_an_exception @test:tests.test_storage_domains.AdmissionLinearisationTests.test_a_multi_domain_rollback_uses_the_originating_ledgers_only @test:tests.test_storage_domains.AdmissionLinearisationTests.test_a_remount_during_admission_never_returns_a_reservation_of_the_old_generation @test:tests.test_storage_domains.AdmissionLinearisationTests.test_a_summary_never_raises_or_mixes_states_while_the_collector_changes_the_domain @test:tests.test_storage_domains.AdmissionLinearisationTests.test_an_admitted_reservation_records_the_identity_and_generation_it_was_validated_against @test:tests.test_storage_domains.AdmissionLinearisationTests.test_an_existing_reservation_settles_while_its_domain_is_unavailable @test:tests.test_storage_domains.AdmissionLinearisationTests.test_an_unsafe_domain_admits_nothing_and_a_published_state_is_never_older_than_the_last_collector_pass @test:tests.test_storage_domains.AdmissionLinearisationTests.test_performance_admission_is_unaffected_by_creative_storage_failing_mid_admission @test:tests.test_storage_domains.AdmissionLinearisationTests.test_shared_substitution_preserves_existing_reservations_and_refuses_new_work @test:tests.test_storage_domains.AdmissionLinearisationTests.test_the_collector_refresh_is_the_only_entry_that_probes @test:tests.test_storage_domains.AdmissionLinearisationTests.test_the_domain_becoming_unavailable_before_the_reservation_is_acquired_is_refused @test:tests.test_storage_domains.AdmissionLinearisationTests.test_the_domain_becoming_unsafe_after_the_reservation_is_acquired_is_refused_and_released @test:tests.test_storage_domains.AdmissionLinearisationTests.test_the_reviewer_reproduction_shared_storage_substituted_during_admission
  Scenario: Admission returns a reservation only for a domain state that was current once the reservation existed (simulated; deterministic interleavings)
    Given a creative domain that becomes unsafe, unavailable, substituted or remounted at a chosen point inside an admission
    When the request is admitted, singly or for several domains, with a concurrent collector refresh or summary
    Then no reservation is returned for a state that was not current, exactly the acquired reservation is released on its originating ledger, nothing is leaked or orphaned, performance admission is unaffected, existing reservations settle, and summaries neither raise nor mix states

  @status:implemented @spec:A128 @adr:0044 @adr:0020 @test:tests.test_storage_domains.AuthoritativeCompositionTests.test_a_declared_path_that_differs_but_is_the_same_filesystem_is_accepted @test:tests.test_storage_domains.AuthoritativeCompositionTests.test_a_future_category_is_registered_once_and_enforced_by_the_same_authority @test:tests.test_storage_domains.AuthoritativeCompositionTests.test_a_shared_creative_domain_needs_the_whole_registry_to_agree @test:tests.test_storage_domains.AuthoritativeCompositionTests.test_an_adopted_authority_is_unverified_until_the_first_collector_pass @test:tests.test_storage_domains.AuthoritativeCompositionTests.test_an_authority_that_measures_the_creative_filesystem_is_refused_in_both_domains @test:tests.test_storage_domains.AuthoritativeCompositionTests.test_an_authority_whose_parts_disagree_cannot_be_constructed @test:tests.test_storage_domains.AuthoritativeCompositionTests.test_an_equivalent_declared_policy_is_adopted_and_enforced @test:tests.test_storage_domains.AuthoritativeCompositionTests.test_conflicting_item_ceilings_reserves_ownership_and_labels_are_rejected @test:tests.test_storage_domains.AuthoritativeCompositionTests.test_explicit_shared_configuration_has_one_ledger_sampler_and_reserve @test:tests.test_storage_domains.AuthoritativeCompositionTests.test_independent_configuration_keeps_separate_authorities_and_reserves @test:tests.test_storage_domains.AuthoritativeCompositionTests.test_retained_material_on_the_primary_filesystem_is_still_accounted_there @test:tests.test_storage_domains.AuthoritativeCompositionTests.test_the_policy_can_be_derived_from_the_authority_so_there_is_no_second_source @test:tests.test_storage_domains.AuthoritativeCompositionTests.test_the_reviewer_reproduction_conflicting_published_ceilings_is_rejected @test:tests.test_storage_domains.AuthoritativeCompositionTests.test_two_authorities_never_account_for_the_same_filesystem @test:tests.test_storage_domains.AuthoritativeCompositionTests.test_unknown_or_failed_filesystem_identification_never_assumes_independence
  Scenario: An adopted accounting authority fixes the performance policy and filesystem identity, and no filesystem has two authorities (simulated)
    Given a StorageDomains that adopts the existing shared store authority
    When its declared policy, path or measured filesystem disagrees with the authority, or the identity is unknown
    Then construction rejects a contradicting policy, no admission occurs in either domain for a contradicting or unverified path, an equivalent policy and a different path on the same filesystem are accepted, an explicit shared configuration has one ledger, sampler and reserve, and a future category is enforced by the same authority

  @status:hardware @spec:A129 @adr:0044
  Scenario: The secondary SSD is provisioned, mounted by UUID and usable by the Cue user, and Cue stays operational (PARTIAL: see docs/ACCEPTANCE.md)
    Given the OptiPlex with the 256 GB SSD identified by serial and model
    When the provisioning tool has been applied by an authorised maintainer and the appliance is rebooted with and without the disk
    Then the new ext4 filesystem mounts at /srv/cue/creative by UUID, the unprivileged Cue service writes there, the mount point is immutable while unmounted, boot is normal in both cases without emergency mode, USB discovery, audio playback and HID control are unchanged, and trim runs

  @status:planned @spec:A129 @adr:0044
  Scenario: Creative material is promoted into performance storage with verified, resumable, non-destructive steps
    Given unpublished creative material on creative storage and approved for publication
    When it is promoted into performance storage
    Then both filesystems are reserved first, staging stays on the destination, content is verified by digest, one destination commit follows, an interrupted promotion resumes or discards destination staging with the source intact, publication stays separate and the source is never removed because a copy succeeded

  # ---- PR 31 remediation: F01 transition, F02 associations, F04 combined limits, operator feedback (all planned) ----

  @status:planned @spec:A117 @adr:0043 @adr:0036
  Scenario: A format 1 store stays unchanged until timing storage is explicitly enabled
    Given a format 1 store and an observation, approval or publication that pins a revision
    When any timing operation is attempted without the explicit transition
    Then it is refused with a stable code, no timing intent or document is created and every file is byte-identical

  @status:planned @spec:A117 @adr:0043 @adr:0036
  Scenario: The compatibility boundary is durable before the first format 2 timing intent
    Given a store transitioning to format 2
    When the first timing transaction is requested before the boundary is confirmed durable, including after an uncertain commit
    Then it is refused until reconcile succeeds, and no format 2 intent ever exists beside a format 1 catalog

  @status:planned @spec:A117 @adr:0043 @adr:0036
  Scenario: An older reader cannot modify musical data in a transitioned store
    Given a transitioned store and the frozen V4.3 reader
    When the older reader opens it and attempts a library edit
    Then it reports an update-required refusal, no edit is possible, the catalog generation does not advance and nothing is rewritten, collected or deleted

  @status:planned @spec:A117 @adr:0043 @adr:0036
  Scenario: Restart after the transition and before any timing use is safe
    Given a store that has transitioned and has never held timing data
    When it is restarted
    Then it is a valid empty format 2 store, nothing needs recovery and nothing plays

  @status:planned @spec:A117 @adr:0043 @adr:0036
  Scenario: Removing all timing data never lowers the store format
    Given a format 2 store whose every candidate, observation and unpinned revision was removed
    When the store is committed and reopened
    Then it is still format 2 and no automatic downgrade exists

  @status:planned @spec:A117 @adr:0043 @adr:0036
  Scenario: No format transition or compatibility refusal starts audio or changes the selection
    Given a store at any point of the transition and an older reader refusing it
    When the transition, recovery or the refusal occurs
    Then no audio starts, the active and previous selection are unchanged and the V1 USB-only workflow is unaffected

  @status:implemented @spec:A117 @adr:0043 @adr:0040 @test:tests.test_timing_association_immutability.IdentityAndImmutabilityTests.test_a_working_association_candidate_or_observation_never_changes_a_published_build
  Scenario: Changing a working passage association never modifies an approved revision or a published build
    Given an approved revision pinned by a published build and a candidate whose working association then changes
    When the working association is edited and the store is verified
    Then the approved revision documents, the build and its pin are byte-identical and the earlier meaning is unchanged

  @status:implemented @spec:A117 @adr:0043 @adr:0040 @test:tests.test_timing_association_immutability.IdentityAndImmutabilityTests.test_one_profile_document_approved_against_two_structures_is_two_meanings_and_two_revision_documents @test:tests.test_timing_association_immutability.IdentityAndImmutabilityTests.test_a_pin_never_verifies_against_a_song_revision_it_was_not_approved_for
  Scenario: Publishing updated associations requires a new approved revision
    Given an approved revision and a changed association or a changed song structure
    When the operator approves and publishes the change
    Then a new revision document and a new revision identity exist, the earlier revision and every build pinning it are untouched

  @status:planned @spec:A117 @adr:0043 @adr:0040
  Scenario: Identical timing documents with different musical associations stay distinct revisions
    Given two approved revisions that share one profile document but associate their passages differently
    When they are stored, published, backed up and restored
    Then the profile bytes are stored once, the two revision documents and identities stay distinct and neither is treated as equivalent to the other

  @status:planned @spec:A117 @adr:0043 @adr:0037
  Scenario: Restoration remaps local identities without changing approved musical meaning
    Given a restore as a copy that remaps song and cue identities
    When an approved revision with associations is restored
    Then the revision and profile documents keep their digests, the associations still mean the same cues by ordinal and structure, and the build pin resolves

  @status:implemented @spec:A117 @adr:0043 @adr:0036 @test:tests.test_store_timing_pins.CapabilityHonestyTests.test_a_pin_that_no_longer_verifies_refuses_activation_and_preserves_the_selection @test:tests.test_store_timing_pins.CapabilityHonestyTests.test_prepare_refuses_a_broken_pin_and_marks_only_that_build_damaged @test:tests.test_store_timing_pins.InvalidRequestTests.test_a_structure_that_is_not_the_one_in_the_build_is_refused
  Scenario: A missing or inconsistent approved association prevents unsupported playback
    Given a build whose revision document is missing, unreadable, out of range or bound to a different song structure
    When readiness is evaluated
    Then the build is not ready, the reason is stated and nothing is reinterpreted or repaired

  @status:implemented @spec:A118 @adr:0043 @adr:0036 @test:tests.test_store_timing_pin_retention.SurvivalTests.test_builds_sharing_documents_keep_one_physical_copy @test:tests.test_timing_association_immutability.IdentityAndImmutabilityTests.test_returning_to_earlier_knowledge_is_a_new_logical_identity_with_the_same_documents_stored_once
  Scenario: Unchanged document bytes are stored only once
    Given several revisions, candidates and builds that share identical timing document bytes
    When they are committed, published and collected
    Then one object exists per distinct digest and a shared document stays retained while any root names it

  @status:planned @spec:A118 @adr:0043 @adr:0020
  Scenario: Timing retention is evaluated together with audio, archive, receipt and admission limits
    Given timing documents and audio assets at the proposed bounds and supported setlist sizes
    When catalog, archive manifest, receipt closure, intent size and peak temporary storage are measured
    Then every supported configuration has a viable backup and restore path or an explicit export refusal with guidance to supported scopes, no limit is raised wholesale and nothing approved is deleted

  @status:planned @spec:A118 @adr:0043 @adr:0040
  Scenario: Volatile operator feedback is never retained, restored or used as learning input
    Given PERFORMANCE showing a current tempo estimate, tracking state and fallback state through the existing status contracts
    When the appliance restarts and a rehearsal approval is later made
    Then none of that status exists in the store, receipts or archives, none is restored as live timing state and none is an input to the candidate or the approval

  # ---- T0 remediation of review F01 (PR 32, 2026-12-28): the backup viability admission invariant and confirmed bounds ----
  # Allocation: T1 bounds and validators, T2 admission invariant for observation, candidate and approval commits and the transition, T3 publication and
  # revision changes, T5 restore and import, T6 operator view. All planned; none implemented; none has a test.

  @status:planned @spec:A117 @adr:0043 @adr:0040
  Scenario: Confirmed retention bounds are enforced independently of the serialised size bounds
    Given a song at 12 observations, 3 candidate versions and 16 approved revisions and documents at their structural and byte bounds
    When one more observation, candidate or approval, a passage beyond 40, a fifth transition, a fourth uncertainty code or a 65th source digest is committed
    Then each is refused with its own stable code before any change, a document inside the structural bounds but over 32 KiB is refused by the byte bound, and nothing is removed or condensed automatically

  @status:planned @spec:A117 @adr:0043 @adr:0040
  Scenario: A timing-enabled operation that would make retained content impossible to back up completely is refused before it commits
    Given a song whose complete Full backup is possible today
    When a timing observation, candidate, approval or song revision change would push its unique closure beyond any archive limit
    Then the operation is refused with a stable code before any commit, the retained content is byte-identical, and the operator is told which kind of content to remove explicitly

  @status:implemented @spec:A117 @adr:0043 @adr:0031 @test:tests.test_store_timing_pin_performance.ProductionLimitTests.test_exactly_1024_songs_publish_and_1025_are_refused_although_every_song_is_individually_viable @test:tests.test_store_timing_pin_performance.AssetRecordLimitTests.test_8192_distinct_asset_records_sharing_content_publish_and_8193_are_refused_with_every_violated_dimension @test:tests.test_store_timing_pin_performance.ProductionLimitTests.test_exactly_32_required_capabilities_publish_and_33_are_refused
  Scenario: A publication that could not be backed up as one complete performance is refused before the build exists
    Given a setlist whose pinned song closures plus two pinned timing documents per song exceed the Performance archive limits
    When publication is requested
    Then no build, active or previous selection or retention change results, the refusal names every violated dimension with its measured value and its limit, and it never proposes splitting a published performance

  @status:planned @spec:A117 @adr:0043 @adr:0036
  Scenario: Pre-existing oversized legacy content is preserved and inspectable and never made worse in any dimension
    Given a format 1 song or published build already beyond an archive limit, whether in digests, logical asset records, manifest size or another dimension
    When an operation leaves it alone, reduces a violation without worsening another, restores its viability, enlarges an existing violation, or introduces a different violation while reducing the first
    Then the first three succeed, the last two are refused before commit with the worsened dimension named, the content is never altered, removed or hidden, and no oversized content blocks an unrelated operation on viable content

  @status:planned @spec:A117 @adr:0043 @adr:0040
  Scenario: Approved revisions are never removed, condensed or replaced automatically
    Given a song at its approved-revision bound and rolling observations
    When another approval is attempted and when observation condensation is needed
    Then the approval is refused with guidance to retire and remove an unpinned revision explicitly, no approved revision changes, and condensation only produces a visible candidate under the operator-authorised contracts

  @status:planned @spec:A117 @adr:0043 @adr:0020
  Scenario: The timing catalog ceiling and storage ceiling refuse growth and leave reserve and thresholds authoritative
    Given a catalog approaching 16 MiB of timing-related growth and a timing category approaching 1 GiB
    When another timing commit is requested
    Then it is refused before commit with a stable code, the 32 MiB format limit, the reserve and the 85 and 95 percent thresholds are unchanged, and logical references, unique objects, serialised bytes and allocated bytes are reported separately

  @status:planned @spec:A117 @adr:0043 @adr:0036
  Scenario: A timing storage category exists and every timing object is rooted and inventoried
    Given a format 2 store holding observation, candidate, profile and revision documents
    When roots are derived, the inventory is built and collection and verification run
    Then each document is named by a root and an inventory entry, no timing object is reported corrupt or collectable while rooted, and an unknown category is still refused

  # ---- V4T T3: immutable timing pins, derived capability and Performance admission (implemented in this PR; software and real-temporary-filesystem tests only) ----
  # Nothing here is hardware evidence (A21, A22, A42, A46, A117, A118 and I34 stay NOT RUN), plays timing or makes adaptive_timing a playback capability.

  @status:implemented @spec:A117 @adr:0043 @adr:0040 @test:tests.test_store_timing_pins.ExplicitChoiceTests.test_a_pin_is_exactly_the_requested_revision_and_nothing_else @test:tests.test_store_timing_pins.ExplicitChoiceTests.test_without_a_request_no_pin_exists_whatever_timing_is_retained @test:tests.test_store_timing_pins.InvalidRequestTests.test_a_duplicate_or_contradictory_pin_is_refused @test:tests.test_store_timing_pins.InvalidRequestTests.test_a_revision_of_another_song_is_refused @test:tests.test_store_timing_pins.InvalidRequestTests.test_a_wrong_revision_digest_is_refused_and_is_never_replaced @test:tests.test_store_timing_pins.InvalidRequestTests.test_a_retired_revision_is_not_newly_pinned_and_return_is_the_way_back @test:tests.test_store_timing_pins.InvalidRequestTests.test_a_pin_in_a_format_1_store_is_refused_and_never_transitions_it
  Scenario: A publication pins only the approved revision the caller names and nothing is ever chosen for it
    Given retained observations, a candidate, several approved revisions (one retired) and a format 1 and a format 2 store
    When a publication names, per song, an exact revision, none, a duplicate, another song's revision, a wrong digest or a retired revision
    Then only the exact eligible named revision is pinned, every other request is refused before anything is created with the store byte-identical, nothing is defaulted, substituted or reassociated, and a publication never makes the format transition

  @status:implemented @spec:A117 @adr:0043 @test:tests.test_store_timing_pins.BuildFormatTests.test_a_pinned_build_is_format_2_with_the_canonical_block_and_the_derived_capability @test:tests.test_store_timing_pins.BuildFormatTests.test_unknown_malformed_or_contradictory_timing_blocks_fail_closed @test:tests.test_store_timing_pins.BuildFormatTests.test_a_timing_independent_build_of_a_format_2_store_is_the_format_1_document @test:tests.test_store_timing_pins.BuildFormatTests.test_a_format_2_build_without_a_block_or_a_format_1_build_with_one_is_corrupt @test:tests.test_store_timing_pins.BuildFormatTests.test_the_format_2_document_of_an_unchanged_build_never_changes_when_timing_changes_later @test:tests.test_store_timing_pins.CompatibilityTests.test_the_frozen_v43_reader_still_refuses_a_store_with_a_pinned_build_and_changes_no_byte
  Scenario: A published build is written at the lowest compatible format and an existing build is never rewritten
    Given builds published with and without a timing pin from a format 2 store and a hostile or malformed pin block
    When they are written, read, verified and the timing knowledge later changes
    Then a build without a pin is the format 1 document, a build with one is format 2 with the complete pinned closure, unknown keys, identities and formats fail closed and no existing build byte changes

  @status:implemented @spec:A117 @adr:0043 @test:tests.test_store_timing_pins.CapabilityHonestyTests.test_a_valid_pinned_build_is_structurally_valid_and_inspectable_but_names_the_missing_capability @test:tests.test_store_timing_pins.CapabilityHonestyTests.test_adaptive_timing_is_not_a_playback_capability_of_this_release @test:tests.test_store_timing_pins.CapabilityHonestyTests.test_activation_verifies_the_chain_reports_the_gap_and_playback_is_refused @test:tests.test_store_timing_pins.CapabilityHonestyTests.test_rollback_to_a_build_whose_pin_no_longer_verifies_is_refused_and_preserves_the_selection @test:tests.test_store_timing_pins.CapabilityHonestyTests.test_a_restart_selects_prepares_and_plays_nothing @test:tests.test_store_timing_pins.CapabilityHonestyTests.test_a_stated_opaque_adaptive_timing_requirement_without_pins_keeps_its_old_meaning @test:tests.test_store_timing_pins.CapabilityHonestyTests.test_a_later_timing_independent_publication_does_not_inherit_the_derived_requirement
  Scenario: A build that pins timing is verified and retained but is never ready for playback in this release
    Given a published build that pins an approved revision and a release that does not support adaptive timing
    When it is inspected, activated, rolled back to, prepared and the appliance restarts
    Then adaptive_timing is derived from the pin and named as the missing capability, the build is structurally valid and inspectable, playback is refused without a free-running fallback, a refusal preserves the active and previous selection and nothing starts

  @status:implemented @spec:A117 @adr:0043 @test:tests.test_store_timing_pin_performance.RepresentationTests.test_the_measure_is_the_export_of_the_projected_build_with_its_pins_and_nothing_that_learned @test:tests.test_store_timing_pin_performance.RepresentationTests.test_the_measure_uses_the_exact_pinned_song_revision_not_the_latest_editable_one @test:tests.test_store_timing_pin_performance.ReducedLimitAndSizeTests.test_the_manifest_dimension_is_exact_at_its_limit_and_refused_one_over @test:tests.test_store_timing_pin_performance.ReducedLimitAndSizeTests.test_several_violated_dimensions_are_all_reported @test:tests.test_store_timing_pin_performance.ReducedLimitAndSizeTests.test_a_scope_that_cannot_be_measured_fails_closed_and_changes_nothing @test:tests.test_store_timing_pin_performance.ProductionLimitTests.test_reserved_metadata_exactly_at_the_limit_publishes_and_one_over_is_refused @test:tests.test_store_timing_pin_performance.ProductionLimitTests.test_a_pinned_build_of_another_setlist_is_not_blocked_by_an_oversized_legacy_one @test:tests.test_store_timing_pin_performance.IndependenceTests.test_the_t2_full_scope_guard_still_runs_for_a_pinned_publication
  Scenario: A published performance is admitted as one indivisible Performance scope measured from its projected immutable build
    Given a projected build with its pinned song revisions, selected asset records, gains, capabilities, reserved metadata and pinned timing documents
    When it is measured by the one evaluator at, one below and one above each limit, with historical pins, shared digests and several simultaneous violations
    Then only the projected build's own export is measured (never unrelated history or the latest editable revisions), digests count physically once and asset records independently, an unmeasurable scope or any violation is refused as BACKUP_NOT_VIABLE naming the Performance scope, and the T2 Full scope guard still applies independently

  @status:implemented @spec:A117 @adr:0043 @adr:0036 @test:tests.test_store_timing_pin_recovery.DeathAtEveryBoundaryTests.test_publication_of_a_pinned_build_survives_a_killed_process_at_every_boundary @test:tests.test_store_timing_pin_recovery.DeathAtEveryBoundaryTests.test_activation_and_rollback_of_a_pinned_build_are_atomic_at_every_boundary @test:tests.test_store_timing_pin_recovery.InjectedFailureTests.test_eio_at_every_boundary_is_nothing_committed_or_visibly_unconfirmed @test:tests.test_store_timing_pin_recovery.InjectedFailureTests.test_enospc_at_every_physical_write_commits_nothing_and_leaves_no_residue @test:tests.test_store_timing_pin_recovery.InjectedFailureTests.test_a_failed_directory_sync_after_the_rename_is_uncertain_and_reconciles_to_the_complete_build
  Scenario: Publication, activation and rollback of a pinned build are atomic at every durability boundary
    Given a real temporary store and the existing fault points
    When a process is killed or EIO, ENOSPC or an uncertain durability is injected at every boundary of publishing, activating or rolling back a pinned build
    Then the old state or the complete new state remains, no build exists without its complete timing dependencies, no retention root is missing, nothing unsafe is collected and no unsupported performance becomes silently active

  @status:implemented @spec:A117 @adr:0043 @adr:0036 @test:tests.test_store_intent_cache.AccumulationTests.test_repeated_successful_transactions_leave_no_entries @test:tests.test_store_intent_cache.AccumulationTests.test_repeated_export_transactions_leave_no_entries @test:tests.test_store_intent_cache.FailedCleanupTests.test_a_failed_clearing_after_a_confirmed_commit_keeps_the_evidence_and_it_stays_protected @test:tests.test_store_intent_cache.FailedCleanupTests.test_recovery_converges_the_cache_on_what_is_outstanding @test:tests.test_store_intent_cache.EvidenceStillProtectedTests.test_a_changed_active_export_intent_still_blocks_mutation_and_the_entry_survives_the_refusal @test:tests.test_store_intent_cache.EvidenceStillProtectedTests.test_an_uncertain_commit_keeps_every_outstanding_entry_until_it_is_reconciled
  Scenario: The pending-intent evidence cache holds exactly the outstanding evidence
    Given a long-running store that completes many transactions and exports and some whose cleanup or durability fails
    When transactions finish, cleanup is retried and recovery runs
    Then the exact-byte evidence of a cleared transaction is forgotten, that of an unresolved, residual, active or uncertain one is kept, a changed known intent still blocks mutation, and no full recovery or background work is needed
