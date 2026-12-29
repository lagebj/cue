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

  @status:implemented @spec:A56 @adr:0045 @test:tests.test_resources_manager.EffectiveAvailabilityTests.test_all_gates_make_it_available_and_there_is_no_force_flag @test:tests.test_resources_manager.EffectiveAvailabilityTests.test_no_engine_selected_means_nothing_is_effective_on_engine_grounds @test:tests.test_resources_manager.EffectiveAvailabilityTests.test_nothing_is_available_until_every_gate_is_satisfied_and_each_reason_is_specific @test:tests.test_resources_manager.EffectiveAvailabilityTests.test_unavailable_storage_blocks_everything_without_a_fallback @test:tests.test_resources_manager.EnablementTests.test_a_group_toggle_never_overwrites_a_childs_own_choice @test:tests.test_resources_manager.EnablementTests.test_changes_need_management_mode_and_an_idle_appliance_and_a_current_revision @test:tests.test_resources_manager.EnablementTests.test_disabling_is_reversible_persistent_and_leaves_everything_else_alone @test:tests.test_resources_manager.EnablementTests.test_unknown_ids_are_refused_and_the_state_survives_a_corrupt_file_unreset
  Scenario: Availability is derived and enablement is reversible, persistent and group-safe
    Given installed, verified, licensed and qualified sources
    When a source or a package group is disabled and re-enabled, in and out of MANAGEMENT or idle
    Then availability is derived with specific reasons, there is no force flag, a group switch never overwrites a child's own choice, nothing else changes, and non-management or busy requests are refused

  @status:implemented @spec:A56 @adr:0045 @test:tests.test_resources_manager.CeilingTests.test_the_ceiling_is_exactly_fifty_gibibytes_and_distinct_from_the_reserve @test:tests.test_resources_manager.ProvisioningPlanTests.test_a_failed_removal_leaves_the_state_unchanged @test:tests.test_resources_manager.ProvisioningPlanTests.test_a_plan_counts_archive_and_expansion_reports_conflicts_and_never_raises_the_ceiling @test:tests.test_resources_manager.ProvisioningPlanTests.test_lowering_the_ceiling_below_use_needs_an_operator_and_evicts_nothing @test:tests.test_resources_manager.ProvisioningPlanTests.test_the_creative_reserve_and_free_space_bound_the_plan @test:tests.test_resources_manager.ProvisioningPlanTests.test_uninstall_previews_impact_needs_confirmation_and_keeps_enablement_choices @test:tests.test_resources_manager.ProvisioningPlanTests.test_unknown_sizes_are_never_asserted_to_fit
  Scenario: The 50 GiB ceiling bounds provisioning plans and never evicts
    Given sizes known and unknown for the selected packages
    When a provisioning plan is made, or the ceiling is lowered below usage
    Then conflicts are reported with exact bytes, unknown sizes are never asserted to fit, the ceiling never rises and nothing is evicted

  @status:implemented @spec:A56 @adr:0045 @test:tests.test_resources_manager.IndependenceTests.test_no_performance_path_module_imports_the_resource_package @test:tests.test_resources_manager.IndependenceTests.test_the_resource_package_has_no_network_or_process_capability @test:tests.test_resources_manager.IndependenceTests.test_the_state_document_is_plain_json_on_the_creative_filesystem_only
  Scenario: Approved playback never depends on the resource catalogue
    Given the playback and appliance modules
    When their imports are examined
    Then none imports the resource package, and the resource package has no network or process capability
