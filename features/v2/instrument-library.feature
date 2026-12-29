# Cue V2 behavioural scenarios: sampled instrument library, capability catalogue and provisioning
# NOT executed by a BDD framework. See docs/specs/README.md for the status tags. Every scenario here is @status:proposed (the governing ADR is Proposed) or @status:hardware;
# none is implemented, hardware-qualified or passing. Owner-directed refinement of 2026-12-25 (spec sections 8.5 to 8.7 and 10.4).

Feature: Factory instrument library, capability catalogue and offline provisioning

  @status:proposed @spec:A56 @spec:§8.5 @decision:0033
  Scenario: Free versioned acoustic instruments are provisioned explicitly and used offline
    Given a fixture instrument library with recorded version, digest, licence and attribution
    And the appliance is idle in MANAGEMENT with no network
    When the operator provisions it, and provisions it again
    Then the instruments are installed once, the second run changes nothing, and the catalogue records the provenance
    And nothing is downloaded, updated or replaced at start-up, in rehearsal or in PERFORMANCE

  @status:proposed @spec:A57 @spec:§8.5.6 @decision:0033
  Scenario: A missing or incompatible instrument is reported without substitution
    Given a draft layer that uses an instrument that is missing, corrupt or incompatible
    When the draft is validated or rendered
    Then the layer is reported with a stable reason and no other instrument is substituted silently

  @status:proposed @spec:A57 @spec:§8.5.3 @decision:0033
  Scenario: Synthetic brass or filtered audio is never presented as a sampled trumpet or mute
    Given a catalogue where the sampled Harmon-muted trumpet is unavailable
    When a layer asks for a Harmon-muted trumpet
    Then the request is reported as unavailable and a simulated mute is not offered as the sampled articulation

  @status:proposed @spec:A58 @spec:§11.1 @decision:0033 @adr:0020
  Scenario: An instrument installation that violates storage admission is refused safely
    Given an installation whose archive, extraction, scratch and concurrent reservations exceed the instrument ceiling or the global reserve
    When the operator starts the installation
    Then it is refused before any write and the installed instruments are unchanged
    And an installation interrupted midway leaves the previous complete state

  @status:proposed @spec:A59 @spec:§8.5.7 @decision:0033
  Scenario: Performance playback is independent of installed instruments
    Given an activated published build and no instrument library, sampler or renderer present
    When GO is pressed in PERFORMANCE
    Then the approved bytes play and no instrument is loaded

  @status:proposed @spec:A59 @spec:§8.5.7 @decision:0033
  Scenario: Removing an instrument shows its consequences and never breaks approved audio
    Given drafts that use an installed instrument and an approved asset rendered from it
    When the operator removes the instrument in MANAGEMENT
    Then the affected drafts and recipes that could no longer be regenerated are listed before confirmation
    And the approved asset stays playable and byte-identical

  @status:proposed @spec:A60 @spec:§8.5.5 @decision:0033
  Scenario: Declared instrument capabilities constrain valid recipes
    Given an instrument that declares no legato articulation and a limited note range
    When a recipe asks it for legato or for notes outside its range
    Then the recipe is refused or reported and is not approximated silently

  @status:proposed @spec:A67 @spec:§11.2 @decision:0033 @adr:0020
  Scenario: Cleanup never removes factory instruments
    Given instruments installed and the creative working set and USB cache at their limits
    When automatic cleanup and cache eviction run
    Then no factory instrument is removed and only explicit MANAGEMENT removal can remove one

  @status:hardware @spec:A61 @spec:§8.5.4 @adr:0033
  Scenario: Instruments are qualified by technical validation and by audition on the appliance
    Given candidate instruments provisioned on the OptiPlex
    When clean audition WAVs of original reference phrases are rendered at comparable levels and auditioned by the band
    Then loading, rendering and articulation, resource use, licence and musical quality are recorded separately per instrument
    And unqualified instruments and identified gaps are listed honestly in ACCEPTANCE

  @status:proposed @spec:A84 @spec:§8.9 @decision:0033
  Scenario: A candidate is evaluated in isolation without becoming a dependency
    Given a candidate renderer and a candidate instrument evaluated in the devcontainer with licence-clean fixtures
    When the evaluation finishes
    Then nothing is committed, nothing is installed on the appliance and no recipe or catalogue entry depends on the candidate
    And the candidate was not selected or provisioned in order to be evaluated

  @status:proposed @spec:A84 @spec:§8.9 @decision:0033
  Scenario: Contract and fixture work does not wait for a candidate or hardware evidence
    Given no renderer is selected and no hardware evaluation has run
    When the catalogue, the capability validation and the layer model are exercised against a fake renderer
    Then they behave as specified and none is blocked by selection or by an OptiPlex result

  @status:proposed @spec:A84 @spec:§8.9 @decision:0033
  Scenario: Only qualified, selected and provisioned items are offered as available
    Given instruments that are a candidate, unqualified, a gap, qualified but not provisioned, and qualified and provisioned
    When the catalogue is listed to the operator
    Then only the last is offered as available and the others show their status and reason without substitution

  @status:hardware @spec:A84 @spec:§8.9 @adr:0033
  Scenario: Temporary evaluation on the OptiPlex leaves the V1 baseline and the installed Cue unchanged
    Given an operator-authorised temporary evaluation of a candidate in a scratch location on the OptiPlex
    When it measures resources, footprint, isolation and impact on existing playback and is then removed
    Then the installed Cue, its configuration, the recovery set and the V1 baseline tag are unchanged and no audio played without the operator

  # ADR 0045 (owner decisions CR-01 to CR-08, 2026-12-29): the creative sound-resource catalogue. Implemented with synthetic fixtures only; nothing is acquired, installed, licensed, qualified or physically verified.

  @status:implemented @spec:A56 @spec:§8.5 @adr:0045 @test:tests.test_resource_catalogue.ShippedCatalogueTests.test_a_genuine_muted_trumpet_is_its_own_source_and_distinct_from_open_brass @test:tests.test_resource_catalogue.ShippedCatalogueTests.test_display_names_explain_the_sound_and_originals_stay_as_aliases @test:tests.test_resource_catalogue.ShippedCatalogueTests.test_every_owner_named_product_family_is_present @test:tests.test_resource_catalogue.ShippedCatalogueTests.test_every_package_and_every_source_is_mapped_by_the_completeness_report @test:tests.test_resource_catalogue.ShippedCatalogueTests.test_it_loads_and_validates_with_no_problems @test:tests.test_resource_catalogue.ShippedCatalogueTests.test_no_engine_is_selected_and_nothing_is_marked_verified_or_unattended_without_a_url @test:tests.test_resource_catalogue.ShippedCatalogueTests.test_profiles_are_versioned_recipes_without_a_fixed_key_or_tempo @test:tests.test_resource_catalogue.ShippedCatalogueTests.test_the_counts_come_from_the_data_and_are_consistent @test:tests.test_resource_catalogue.ShippedCatalogueTests.test_the_repository_holds_no_third_party_payload @test:tests.test_resource_catalogue.ShippedCatalogueTests.test_the_validator_rejects_dishonest_entries @test:tests.test_resource_catalogue.ShippedCatalogueTests.test_unknown_facts_stay_explicit_and_proposed_defaults_are_labelled
  Scenario: The complete catalogue is present, honest and mapped
    Given the shipped structured catalogue of provider packages and sound sources
    When it is loaded and validated
    Then every concrete named candidate is a package or source with a completeness row, unknown facts are explicit, no licence is marked verified, no engine is selected and no payload is in the repository

  @status:implemented @spec:A56 @adr:0045 @test:tests.test_resources_manager.SecureInstallTests.test_a_clean_archive_installs_atomically_and_records_identity @test:tests.test_resources_manager.SecureInstallTests.test_bombs_budgets_digests_and_sizes_are_bounded @test:tests.test_resources_manager.SecureInstallTests.test_collisions_executables_and_missing_samples_fail_closed @test:tests.test_resources_manager.SecureInstallTests.test_html_error_pages_and_unsupported_or_corrupt_archives_are_refused_honestly @test:tests.test_resources_manager.SecureInstallTests.test_nothing_in_the_archive_is_ever_run @test:tests.test_resources_manager.SecureInstallTests.test_unsafe_members_are_all_refused_and_nothing_is_extracted
  Scenario: A provider archive is validated and installed safely or refused
    Given an archive that is a web page, unsupported, unsafe, colliding, executable, a bomb or mismatched
    When it is inspected and installed
    Then it is refused with stable reasons, nothing is extracted or run, and a valid archive installs atomically and never replaces an installed version in place

  @status:implemented @spec:A56 @adr:0045 @test:tests.test_resources_lifecycle.EffectiveAvailabilityTests.test_all_gates_make_it_available_and_there_is_no_force_flag @test:tests.test_resources_lifecycle.EffectiveAvailabilityTests.test_no_available_resource_while_no_engine_is_selected @test:tests.test_resources_lifecycle.EffectiveAvailabilityTests.test_nothing_is_available_until_every_gate_holds_and_each_reason_is_specific @test:tests.test_resources_lifecycle.PersistenceTests.test_a_malformed_incomplete_or_inconsistent_document_fails_closed_and_is_never_reset @test:tests.test_resources_lifecycle.PersistenceTests.test_changes_need_management_mode_an_idle_appliance_and_a_current_revision @test:tests.test_resources_lifecycle.PersistenceTests.test_concurrent_changes_are_serialised_and_none_is_lost @test:tests.test_resources_lifecycle.PersistenceTests.test_disabling_is_reversible_and_changes_nothing_else @test:tests.test_resources_lifecycle.PersistenceTests.test_enablement_survives_replacement_restart_and_reload @test:tests.test_resources_lifecycle.PersistenceTests.test_evidence_bound_to_a_digest_the_artifact_does_not_have_is_inapplicable_even_if_persisted
  Scenario: Availability is derived and enablement is reversible, persistent and group-safe
    Given installed, verified, licensed and qualified sources
    When a source or a package group is disabled and re-enabled, in and out of MANAGEMENT or idle
    Then availability is derived with specific reasons, there is no force flag, a group switch never overwrites a child's own choice, nothing else changes, and non-management or busy requests are refused

  @status:implemented @spec:A56 @adr:0045 @test:tests.test_resources_lifecycle.CeilingTests.test_the_ceiling_is_exactly_fifty_gibibytes_and_distinct_from_the_reserve @test:tests.test_resources_lifecycle.FailClosedStorageTests.test_a_deliberately_shared_creative_path_is_refused_so_resources_never_reach_the_system_ssd @test:tests.test_resources_lifecycle.FailClosedStorageTests.test_a_missing_creative_mount_never_writes_to_the_system_directory @test:tests.test_resources_lifecycle.FailClosedStorageTests.test_a_plan_is_read_only_and_a_plan_that_does_not_fit_cannot_be_reserved @test:tests.test_resources_lifecycle.FailClosedStorageTests.test_a_substituted_filesystem_at_the_creative_path_is_refused_before_a_write @test:tests.test_resources_lifecycle.FailClosedStorageTests.test_concurrent_admission_never_over_commits_and_a_failure_releases_its_reservation @test:tests.test_resources_lifecycle.FailClosedStorageTests.test_execution_requires_management_and_idle_and_lowering_the_ceiling_evicts_nothing @test:tests.test_resources_lifecycle.FailClosedStorageTests.test_installed_and_replacement_versions_coexist_in_the_accounting @test:tests.test_resources_lifecycle.FailClosedStorageTests.test_installed_bytes_plus_pending_plus_staging_beyond_the_ceiling_is_refused_despite_free_space @test:tests.test_resources_lifecycle.FailClosedStorageTests.test_the_category_ceiling_can_hold_while_the_filesystem_reserve_is_violated @test:tests.test_resources_lifecycle.FailClosedStorageTests.test_the_domain_changing_between_planning_and_execution_stales_the_plan @test:tests.test_resources_lifecycle.FailClosedStorageTests.test_the_exact_ceiling_fits_and_one_byte_over_does_not @test:tests.test_resources_lifecycle.FailClosedStorageTests.test_the_overview_comes_from_the_authoritative_accounting @test:tests.test_resources_lifecycle.FailClosedStorageTests.test_the_review_reproduction_unavailable_creative_storage_never_fits @test:tests.test_resources_lifecycle.FailClosedStorageTests.test_unknown_or_invalid_sizes_and_unknown_free_space_never_fit @test:tests.test_resources_lifecycle.ProvisioningAndUninstallTests.test_a_failed_removal_leaves_the_state_unchanged @test:tests.test_resources_lifecycle.ProvisioningAndUninstallTests.test_lists_meaning_first_hide_unavailable_by_default_and_search_original_names @test:tests.test_resources_lifecycle.ProvisioningAndUninstallTests.test_operator_assisted_packages_are_never_presented_as_unattended @test:tests.test_resources_lifecycle.ProvisioningAndUninstallTests.test_uninstall_previews_impact_needs_confirmation_and_keeps_preferences
  Scenario: The 50 GiB ceiling bounds provisioning plans and never evicts
    Given sizes known and unknown for the selected packages
    When a provisioning plan is made, or the ceiling is lowered below usage
    Then conflicts are reported with exact bytes, unknown sizes are never asserted to fit, the ceiling never rises and nothing is evicted

  @status:implemented @spec:A56 @adr:0045 @test:tests.test_resources_manager.IndependenceTests.test_no_performance_path_module_imports_the_resource_package @test:tests.test_resources_manager.IndependenceTests.test_the_resource_package_has_no_network_or_process_capability
  Scenario: Approved playback never depends on the resource catalogue
    Given the playback and appliance modules
    When their imports are examined
    Then none imports the resource package, and the resource package has no network or process capability

  @status:implemented @spec:A56 @adr:0045 @test:tests.test_resources_lifecycle.ArtifactBoundEvidenceTests.test_a_changed_archive_digest_with_identical_content_is_also_a_different_artifact @test:tests.test_resources_lifecycle.ArtifactBoundEvidenceTests.test_a_renderer_change_invalidates_renderer_dependent_qualification @test:tests.test_resources_lifecycle.ArtifactBoundEvidenceTests.test_a_restricted_licence_verdict_is_never_available @test:tests.test_resources_lifecycle.ArtifactBoundEvidenceTests.test_an_exact_repair_keeps_the_still_valid_evidence_and_preferences @test:tests.test_resources_lifecycle.ArtifactBoundEvidenceTests.test_catalogue_level_claims_never_make_an_artifact_verified @test:tests.test_resources_lifecycle.ArtifactBoundEvidenceTests.test_licence_and_qualification_cannot_be_recorded_for_what_is_not_installed @test:tests.test_resources_lifecycle.ArtifactBoundEvidenceTests.test_the_review_reproduction_a_replaced_version_does_not_inherit_qualification @test:tests.test_resources_lifecycle.ArtifactBoundEvidenceTests.test_the_same_version_label_with_changed_content_is_a_different_artifact @test:tests.test_resources_lifecycle.ArtifactBoundEvidenceTests.test_uninstall_then_a_different_artifact_does_not_restore_history @test:tests.test_resources_lifecycle.ArtifactBoundEvidenceTests.test_uninstall_then_the_identical_artifact_still_needs_fresh_evidence
  Scenario: Licence, integrity and qualification evidence belongs to the exact artifact and renderer
    Given a qualified package whose artifact is replaced, repaired, uninstalled and reinstalled, or whose renderer changes
    When effective availability is derived
    Then evidence for another artifact or renderer never applies, an exact repair keeps its still-valid evidence, operator preferences survive and no licence evidence is fabricated

  @status:implemented @spec:A56 @adr:0045 @test:tests.test_resources_fourth.F14.test_a_changed_policy_stales_the_plan @test:tests.test_resources_fourth.F14.test_a_changed_storage_domain_or_generation_stales_the_plan @test:tests.test_resources_fourth.F14.test_a_failed_executor_releases_and_a_new_plan_can_be_made @test:tests.test_resources_fourth.F14.test_a_modified_or_recomputed_plan_identifier_is_not_a_plan @test:tests.test_resources_fourth.F14.test_a_plan_is_single_use_and_a_forged_copy_of_a_used_plan_is_refused @test:tests.test_resources_fourth.F14.test_a_plan_issued_by_another_manager_or_after_a_restart_is_not_accepted @test:tests.test_resources_fourth.F14.test_an_unchanged_plan_reserves_exactly_what_it_stated_and_no_more @test:tests.test_resources_fourth.F14.test_artifact_digests_are_recorded_only_when_supplied_and_well_formed @test:tests.test_resources_fourth.F14.test_changed_storage_obligations_after_planning_are_judged_at_reservation @test:tests.test_resources_fourth.F14.test_concurrent_reservations_reach_but_never_pass_the_category_ceiling @test:tests.test_resources_fourth.F14.test_every_modified_field_is_refused @test:tests.test_resources_fourth.F14.test_missing_creative_storage_refuses_planning_and_reservation_and_writes_nothing @test:tests.test_resources_fourth.F14.test_mode_and_idle_restrictions_apply_to_reservation_and_planning_is_read_only @test:tests.test_resources_fourth.F14.test_no_automatic_eviction_and_no_ceiling_increase @test:tests.test_resources_fourth.F14.test_the_review_reproduction_a_zero_byte_plan_cannot_be_reserved @test:tests.test_resources_fourth.F14.test_unsubstantiated_shared_byte_deductions_are_ignored_and_reported
  Scenario: A provisioning reservation is bound to the plan Cue issued
    Given a provisioning plan that fits
    When the plan is modified, recomputed, reused, made stale, or reserved concurrently and without storage
    Then only the unmodified plan Cue registered is reserved, for exactly the bytes re-derived from its registered measurements, through the authoritative ledger, single-use, and nothing is written, evicted or raised

  @status:implemented @spec:A56 @adr:0045 @test:tests.test_resources_fourth.F15.test_a_missing_creative_mount_never_creates_a_directory_on_the_system_filesystem @test:tests.test_resources_fourth.F15.test_an_unknown_source_is_still_a_clear_error @test:tests.test_resources_fourth.F15.test_an_unreadable_persisted_state_is_reported_unknown_with_the_real_reason @test:tests.test_resources_fourth.F15.test_browsing_creates_modifies_and_removes_nothing @test:tests.test_resources_fourth.F15.test_mode_and_mutation_restrictions_remain_intact_without_storage @test:tests.test_resources_fourth.F15.test_musical_descriptions_search_and_filters_work_without_storage @test:tests.test_resources_fourth.F15.test_overview_listing_and_detail_agree_that_the_state_is_unknown_not_empty @test:tests.test_resources_fourth.F15.test_previously_installed_and_qualified_resources_come_back_after_a_remount_from_the_actual_state @test:tests.test_resources_fourth.F15.test_the_review_reproduction_the_catalogue_lists_without_creative_storage
  Scenario: The catalogue is browsable without creative storage and never misreports unknown state as empty
    Given creative storage that is unmounted, substituted, shared, never mounted or whose state cannot be read
    When the overview, the listing and a detail are requested
    Then every source is unavailable with the real reason, the installed and qualified state is reported unknown, search and filters still work, nothing is created, reset or rewritten and the actual state returns after a remount
