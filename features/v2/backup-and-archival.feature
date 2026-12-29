# Cue V2 behavioural scenarios: setlist export, archival and restoration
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
# Scenarios tagged implemented are backed by automated tests over REAL temporary store and archive files, SIMULATED removable media and a SIMULATED controller (V4.1 evidence and review contracts; V4.3 export, restore, archival and the capability integration). Anything physical (@requires-hardware: A42, A46) remains NOT RUN; V2 development is authorised (docs/ROADMAP.md, 2026-12-25), which promotes none of them.
# ADR 0031 was accepted as a contract on 2026-12-26; the archive architecture is ADR 0037 (Accepted 2026-12-26, unimplemented, V4.3); planned scenarios depend on it, implemented ones do not.

Feature: Setlist export, archival and restoration

  @status:implemented @spec:A39 @spec:§11.4 @adr:0031 @test:tests.test_backup_service.ScenarioTests.test_a_usb_only_setlist_is_exported_without_modifying_the_import_device_and_restores_in_order
  Scenario: Export a USB-only setlist without modifying the original import device
    Given an active setlist imported from a root-only USB stick
    And a separate writable backup device selected and confirmed by the operator
    When the setlist is saved to the backup device while idle
    Then the archive verifies and a receipt records the exported revision and profile
    And the original import stick is byte-for-byte unchanged and was never mounted writable
    And restoring the archive reproduces the same cues in the same order

  @status:implemented @spec:A40 @spec:§11.4.2 @adr:0031 @test:tests.test_archive_roundtrip.RoundTripTests.test_composite_structure_bus_routing_and_gains_round_trip
  Scenario: Export a composite setlist of imported and generated stereo audio
    Given a published setlist with imported audio and approved generated stereo assets
    When it is exported
    Then the archive holds the finite approved assets, the cue and layer structure and the deterministic playback instructions
    And an indefinite layer is a finite asset with instructions, not a long rendered recording

  @status:implemented @spec:A41 @spec:§11.4.2 @adr:0031 @test:tests.test_archive_roundtrip.RoundTripTests.test_composite_structure_bus_routing_and_gains_round_trip @test:tests.test_archive_roundtrip.RoundTripTests.test_reserved_future_capability_metadata_is_preserved_reported_and_never_interpreted
  Scenario: Buses, loops, timing, gain and stereo placement survive a round trip
    Given a composite cue with independent Bus A and Bus B, offsets, loop regions, crossfades, STOP behaviour, pinned gains and authored placement
    When it is exported and restored
    Then the restored playback instructions and asset digests are identical to the exported revision
    And simulated playback of the restored cue equals simulated playback of the original

  @status:implemented @spec:A42 @spec:§11.4.8 @adr:0031 @requires-hardware @test:tests.test_backup_service.RestoreTests.test_a_clean_instance_restores_the_whole_setlist_with_its_identities @test:tests.test_backup_service.RestoreTests.test_a_performance_backup_carries_no_editable_draft
  Scenario: A performance backup restores into a clean instance without creative components
    Given a performance backup and a clean compatible Cue instance with no AI, synthesis, rendering, network or original stick
    When it is restored and then activated explicitly while idle
    Then the approved revision plays with the original cue order, buses and stop behaviour
    And no component needed only for creation is required

  @status:implemented @spec:A43 @spec:§11.4.8 @adr:0031 @test:tests.test_backup_service.RestoreTests.test_a_full_backup_restores_the_editable_draft_so_creative_editing_can_continue
  Scenario: A full project backup restores and creative editing continues
    Given a full project backup with recipes, retained sources and an editable arrangement
    When it is restored into a clean instance
    Then the operator can author a new revision from the restored arrangement
    And the restored published revision is not altered

  @status:implemented @spec:A44 @spec:§11.4.8 @adr:0031 @test:tests.test_backup_service.RestoreTests.test_a_song_selection_restores_only_those_songs_and_no_setlist
  Scenario: A single song is exported and restored into another setlist
    Given a song exported on its own
    When it is restored and added to a different setlist
    Then its identity, cues and playback semantics are preserved
    And no unrelated song is restored or modified

  @status:implemented @spec:A45 @spec:§11.4.4 @adr:0031 @test:tests.test_backup_service.BackupTests.test_an_insufficient_medium_is_refused_before_writing @test:tests.test_archive_roundtrip.AdmissionTests.test_insufficient_medium_capacity_is_refused_before_a_byte_is_written
  Scenario: Export is refused when the target capacity is insufficient
    Given a selected backup device whose free space cannot hold the asset closure and overhead
    When the operator confirms an export
    Then it is refused before anything is written
    And the required and available bytes are shown

  @status:implemented @spec:A46 @spec:§11.4.4 @adr:0031 @requires-hardware @test:tests.test_backup_service.FailureEvidenceTests.test_removal_of_the_medium_is_an_interrupted_attempt @test:tests.test_archive_roundtrip.FailureTests.test_removal_during_the_stream_is_reported_as_removal
  Scenario: USB removal during export leaves local content undamaged
    Given an export in progress
    When the backup device is removed, a write fails or the target fills
    Then the export ends as failed and the partial archive is marked incomplete and never presented as a valid backup
    And local assets, published builds and earlier verified receipts are untouched

  @status:implemented @spec:A47 @spec:§11.4.8 @adr:0031 @test:tests.test_backup_service.RestoreTests.test_a_corrupt_archive_is_refused_before_any_mutation @test:tests.test_archive_adversarial.AdversarialTests.test_a_missing_completion_marker_is_an_incomplete_archive @test:tests.test_archive_adversarial.AdversarialTests.test_a_flipped_bit_is_corrupt_with_the_right_size @test:tests.test_archive_adversarial.AdversarialTests.test_a_dependency_missing_from_the_asset_table_is_refused
  Scenario Outline: Corrupt or incomplete archives are rejected
    Given an archive that is <defect>
    When restore is requested
    Then it is rejected with the reason and nothing is staged into the library
    And no missing audio is substituted or regenerated

    Examples:
      | defect                                   |
      | truncated                                |
      | failing an asset checksum                |
      | missing a required asset dependency      |
      | missing its completion marker            |

  @status:implemented @spec:A48 @spec:§11.4.6 @adr:0031 @test:tests.test_backup_controller.ArchivalFlowTests.test_material_pinned_by_the_active_performance_is_refused @test:tests.test_store_evidence.ArchivalTests.test_a_song_in_a_setlist_a_build_a_pin_or_a_transaction_is_refused_by_the_store_itself
  Scenario: Assets referenced by protected revisions cannot be deleted or archived
    Given assets used by the active or previous published revision, a pinned asset and a pending transaction
    And a verified export that covers them
    When deletion or archival is requested
    Then it is refused with the protecting references listed

  @status:implemented @spec:A49 @spec:§11.4.6 @adr:0031 @test:tests.test_store_evidence.ArchivalTests.test_archival_commits_metadata_then_reclaims_exactly_the_unreferenced_bytes @test:tests.test_store_evidence.ArchivalTests.test_a_shared_asset_stays_while_another_song_uses_it @test:tests.test_backup_service.ScenarioTests.test_an_archived_song_is_restored_from_its_backup_as_the_same_approved_content
  Scenario: Archiving an obsolete song reclaims only unreferenced bytes
    Given an obsolete song that shares some assets with a song in a protected revision
    And a verified export of the song
    When the operator archives it after reviewing the consequences
    Then only bytes with no remaining protected reference are removed
    And the reclaimable figure shown beforehand equals the bytes actually freed

  @status:implemented @spec:A49 @spec:§11.4.6 @adr:0031 @test:tests.test_backup_controller.ArchivalFlowTests.test_unbacked_material_needs_the_second_acknowledgement_and_a_backup_removes_the_need
  Scenario: Archiving a song with created content and no backup needs a doubled confirmation
    Given an unprotected song with created or approved content and no verified export of its current revision
    When archival is requested
    Then the consequences are shown and a first confirmation is required
    And a separate warning states that no backup exists and the removal cannot be undone, and a second confirmation is required
    And nothing is removed unless both are given against an unchanged revision
    And Save setlist to USB is offered from the warning

  @status:implemented @spec:A48 @spec:A49 @spec:§11.4.6 @adr:0031 @test:tests.test_backup_controller.ArchivalFlowTests.test_material_pinned_by_the_active_performance_is_refused
  Scenario: The doubled confirmation never overrides protection
    Given a song used by the active or previous published revision and no verified export
    When archival or deletion is confirmed twice
    Then it is refused with the protecting references listed

  @status:implemented @spec:A50 @spec:§11.4.5 @adr:0031 @test:tests.test_backup_service.BackupTests.test_a_song_edited_after_its_verified_export_is_reported_modified_and_inherits_no_coverage
  Scenario: An edited song is modified since its last verified export
    Given a song with a verified export receipt
    When the song is edited and republished
    Then the new revision shows as modified since last verified export
    And it does not inherit the older revision's backup evidence
    And the display summarises how many songs changed since the last verified backup

  @status:implemented @spec:A51 @spec:§12 @adr:0031 @test:tests.test_archive_adversarial.AdversarialTests.test_a_symbolic_link_is_refused_never_followed @test:tests.test_archive_adversarial.AdversarialTests.test_hostile_and_case_folded_chunk_names_are_unexpected @test:tests.test_archive_adversarial.AdversarialTests.test_a_manifest_naming_a_path_never_uses_it @test:tests.test_archive_adversarial.AdversarialTests.test_a_newer_format_is_refused_with_a_stable_code_and_not_read_further
  Scenario Outline: Unsafe or unsupported archives are refused before any write
    Given an archive whose entry is <entry>
    When restore is requested
    Then it is refused before anything is written outside the staging area

    Examples:
      | entry                                    |
      | a path traversal                         |
      | an absolute path                         |
      | a symbolic link or device node           |
      | a name collision by case or Unicode form |
      | an unsupported or newer archive version  |

  @status:implemented @spec:A52 @spec:§4.1 @adr:0031 @test:tests.test_backup_controller.AdmissionTests.test_storage_lifecycle_is_management_only_and_a_navigator_cannot_use_it
  Scenario: Export, restore and destructive operations are refused during performance
    Given a cue that is STARTING, PLAYING or STOPPING, or PERFORMANCE mode
    When export, restore, archival or removal is requested
    Then it is refused with a stable reason code
    And no audio starts and the armed cue is unchanged

  @status:implemented @spec:A52 @spec:§4.1 @adr:0031 @test:tests.test_backup_controller.BackupFlowTests.test_a_running_backup_blocks_a_mode_change_and_a_second_transaction_and_can_be_cancelled
  Scenario: An operation in progress blocks entering PERFORMANCE
    Given an export in progress in MANAGEMENT
    When the operator requests PERFORMANCE
    Then the transition waits for a safe finish or cancellation or fails without arming uncertain playback

  @status:implemented @spec:A53 @spec:§11.4.8 @adr:0031 @test:tests.test_backup_service.ScenarioTests.test_an_archived_song_is_restored_from_its_backup_as_the_same_approved_content
  Scenario: A previously archived song is restored and plays as approved
    Given a song archived locally after a verified export
    When it is restored from the archive
    Then it reproduces its approved playback behaviour
    And a newer local revision of the same song is never overwritten
    And an identity or revision conflict is resolved by an explicit operator choice

  @status:implemented @spec:A54 @spec:§11.4.4 @adr:0031 @test:tests.test_backup_service.RestoreTests.test_insufficient_local_storage_refuses_with_nothing_changed
  Scenario: Export under local SSD pressure keeps the free-space reserve
    Given local free space near the minimum reserve
    When an export is started
    Then it completes without a large local temporary copy and without violating the reserve
    And if it cannot, it is refused before writing

  @status:implemented @spec:A55 @spec:§11.4.3 @adr:0031 @test:tests.test_backup_controller.RestoreFlowTests.test_restore_through_the_controller_never_activates_and_keeps_conflicting_material @test:tests.test_backup_service.RestoreTests.test_restore_never_activates_arms_or_plays_and_never_regenerates
  Scenario: A backup device never replaces the active setlist
    Given an active setlist and a backup device carrying an archive
    When the device is inserted, restored from or removed
    Then the active setlist, armed cue and playback state are unchanged and no audio starts
    And the device is never imported as a setlist stick

  @status:implemented @spec:A55 @spec:§5.1 @adr:0031 @test:tests.test_backup_service.ScenarioTests.test_the_import_stick_and_an_unprepared_stick_are_never_backup_targets
  Scenario: A setlist stick is not offered as a backup target
    Given a root-only setlist stick that is the source of the active setlist
    When the operator chooses a backup target
    Then the stick is not offered and is never written

  # ---- V4.1: backup evidence and the post-backup review contract (spec 11.5.4, A106); export and restore stay planned ----

  @status:implemented @spec:A106 @spec:A50 @spec:§11.5.4 @adr:0031 @test:tests.test_storage_review.PostBackupReviewTests.test_a_verified_backup_offers_an_optional_review_and_deletes_nothing @test:tests.test_storage_controller.InspectionTests.test_review_and_backup_inspections_return_the_logical_contract
  Scenario: A verified backup offers an optional review and deletes nothing
    Given a completed, read-back-verified backup
    When the completion information is produced
    Then it names the selection, revision, profile, target, verification, size, reclaimable size and media-removal status, offers a dismissable review with nothing selected and no default action, and does not recheck the medium

  @status:implemented @spec:A106 @spec:§11.5.4 @adr:0031 @test:tests.test_storage_review.PostBackupReviewTests.test_failed_or_unverified_backups_create_no_eligibility_and_no_offer @test:tests.test_storage_review.BackupCoverageTests.test_failed_interrupted_cancelled_and_unverified_receipts_never_count
  Scenario: A failed or unverified backup creates no eligibility
    Given a failed, interrupted, cancelled or unverified backup
    When the review is requested
    Then no review is offered, no material becomes eligible and the media is not reported safe to remove

  @status:implemented @spec:A106 @spec:A48 @spec:§11.5.4 @adr:0031 @test:tests.test_storage_review.PostBackupReviewTests.test_protected_songs_in_the_backup_stay_protected_and_free_nothing
  Scenario: Protected material stays protected after a backup
    Given a verified backup that covers a song in the current performance
    When its review is produced
    Then the song stays protected and frees nothing

  @status:implemented @spec:A106 @spec:A50 @spec:§11.5.4 @adr:0031 @test:tests.test_storage_review.BackupCoverageTests.test_a_full_backup_covers_playback_and_editing @test:tests.test_storage_review.BackupCoverageTests.test_a_performance_backup_is_never_presented_as_a_full_backup @test:tests.test_storage_review.BackupCoverageTests.test_a_modified_revision_does_not_inherit_earlier_evidence @test:tests.test_storage_review.BackupCoverageTests.test_a_receipt_that_names_other_digests_covers_nothing_of_this_song @test:tests.test_storage_review.PostBackupReviewTests.test_songs_modified_since_the_backup_are_not_in_its_review @test:tests.test_storage_review.PostBackupReviewTests.test_a_performance_backup_says_it_preserves_playback_only @test:tests.test_storage_review.PostBackupReviewTests.test_unknown_receipt
  Scenario: Performance and Full project backups cover different material and a modified revision inherits no evidence
    Given a Performance backup, a Full project backup and a song revised after its backup
    When coverage and the review are evaluated
    Then a Performance backup is never presented as full, editing material is reported unbacked, and the revised song is changed since backup and absent from the review

  @status:implemented @spec:A106 @spec:A49 @spec:§11.5.4 @adr:0031 @test:tests.test_storage_review.UnbackedAcknowledgementTests.test_removal_without_a_verified_backup_needs_the_separate_acknowledgement @test:tests.test_storage_review.UnbackedAcknowledgementTests.test_an_imported_only_song_needs_only_the_single_confirmation @test:tests.test_storage_review.UnbackedAcknowledgementTests.test_a_performance_backup_leaves_the_editing_material_unbacked @test:tests.test_storage_review.UnbackedAcknowledgementTests.test_a_full_backup_needs_no_acknowledgement_but_still_names_what_would_be_lost @test:tests.test_storage_review.UnbackedAcknowledgementTests.test_changing_the_backup_evidence_changes_the_review_identity @test:tests.test_storage_controller.DestructiveOperationTests.test_the_valid_doubled_workflow_executes_exactly_once @test:tests.test_storage_controller.DestructiveOperationTests.test_a_verified_full_backup_needs_no_acknowledgement
  Scenario: Removal without a verified backup keeps the doubled confirmation and imported-only songs need one
    Given created content with no verified backup of its current revision, and an imported-only song
    When removal is confirmed
    Then the appliance itself requires a second, distinct confirmation for the created content (a caller-asserted flag is refused), a Performance backup does not satisfy it for editing material and the imported-only song needs only the single confirmation

  # ---- V4.1 review remediation (PR 27, findings F01 to F03) ----

  @status:implemented @spec:A106 @spec:A49 @spec:§11.5.4 @adr:0031 @test:tests.test_storage_controller.DestructiveOperationTests.test_a_caller_cannot_assert_the_acknowledgement @test:tests.test_storage_controller.DestructiveOperationTests.test_the_valid_doubled_workflow_executes_exactly_once @test:tests.test_storage_controller.DestructiveOperationTests.test_the_first_token_cannot_complete_the_second_stage @test:tests.test_storage_controller.DestructiveOperationTests.test_the_second_stage_cannot_be_reached_directly @test:tests.test_storage_controller.DestructiveOperationTests.test_a_consumed_confirmation_cannot_be_reused @test:tests.test_storage_controller.DestructiveOperationTests.test_a_confirmation_from_another_session_or_after_reconnect_is_refused @test:tests.test_storage_controller.DestructiveOperationTests.test_stage_one_does_not_survive_a_change_of_revision_selection_or_epoch @test:tests.test_storage_controller.DestructiveOperationTests.test_a_change_of_backup_coverage_or_protection_between_the_stages_refuses_the_removal @test:tests.test_storage_controller.DestructiveOperationTests.test_confirmation_handling_never_starts_or_interrupts_playback @test:tests.test_storage_controller.DestructiveOperationTests.test_the_stage_table_is_bounded @test:tests.test_storage_controller.DestructiveOperationTests.test_a_verified_full_backup_needs_no_acknowledgement @test:tests.test_storage_controller.DestructiveOperationTests.test_protected_material_is_refused_even_with_every_confirmation
  Scenario: The appliance, not the controller, owns the doubled confirmation
    Given created content with no verified backup of its current revision and a controller that asserts it has already confirmed
    When removal is requested with a forged acknowledgement, the second stage is requested directly, a consumed token is reused, or another session, a reconnect, another revision, selection, backup evidence or protection is used
    Then nothing is executed; only the full sequence of two distinct confirmations on one session executes exactly once, one confirmation suffices for fully backed-up material, protected material is refused regardless, and confirmation handling never touches playback

  @status:implemented @spec:A105 @spec:A106 @spec:§11.5.3 @spec:§11.5.4 @adr:0020 @adr:0031 @test:tests.test_storage_reclaimable.ProtectedMaterialReclaimsNothingTests.test_current_and_previous_performance_pinned_and_in_use_songs_report_zero @test:tests.test_storage_reclaimable.ProtectedMaterialReclaimsNothingTests.test_material_referenced_by_another_retained_setlist_stays_protected @test:tests.test_storage_reclaimable.ProtectedMaterialReclaimsNothingTests.test_a_protected_song_sharing_assets_blocks_the_shared_bytes_of_an_eligible_one @test:tests.test_storage_reclaimable.ProtectedMaterialReclaimsNothingTests.test_two_eligible_songs_sharing_assets_free_the_shared_bytes_only_together @test:tests.test_storage_reclaimable.ProtectedMaterialReclaimsNothingTests.test_a_mixed_selection_is_not_executable_and_claims_nothing_as_freed @test:tests.test_storage_reclaimable.ProtectedMaterialReclaimsNothingTests.test_the_overview_uses_the_same_rule
  Scenario: Material that cannot be removed is never reported as reclaimable
    Given songs in the current or previous performance, pinned, in use, in another retained setlist, or sharing assets with a protected song
    When the overview, the entity list, previews, batch previews and the post-backup review are produced
    Then every view reports zero reclaimable bytes for them from one eligibility rule, shared assets are counted once, a mixed selection is not executable and is never silently trimmed

  @status:implemented @spec:A106 @spec:§11.5.4 @adr:0031 @test:tests.test_storage_reclaimable.PartialBackupTests.test_a_performance_backup_reports_separate_coverage_and_risk @test:tests.test_storage_reclaimable.PartialBackupTests.test_the_review_it_leads_to_needs_the_doubled_confirmation_and_says_what_is_lost @test:tests.test_storage_reclaimable.PartialBackupTests.test_a_full_backup_with_complete_coverage_reports_everything_covered @test:tests.test_storage_reclaimable.PartialBackupTests.test_a_historical_receipt_is_reported_separately_from_the_new_backup @test:tests.test_storage_reclaimable.PartialBackupTests.test_a_changed_revision_inherits_no_coverage_and_a_failed_backup_creates_none @test:tests.test_storage_reclaimable.PartialBackupTests.test_every_figure_is_recomputed_from_the_current_inventory_before_a_removal @test:tests.test_storage_reclaimable.PartialBackupTests.test_the_preview_describes_what_would_be_removed
  Scenario: A Performance backup is reported with separate coverage and risk
    Given a song with 300 bytes of playback material and 1,000 bytes of editable source and a verified Performance backup of the playback material only
    When the post-backup review is produced
    Then it reports 300 bytes covered by this backup and 1,000 bytes not covered, says that removing the whole song removes the editable material too, separates historical receipts, inherits nothing for a changed revision, and every figure is recomputed before removal

  @status:planned @spec:A46 @spec:A42 @spec:§11.4.3 @adr:0037
  Scenario: A versioned directory archive is written, verified and completed transactionally on real media
    Given a verified selection and a writable removable device
    When the export streams chunks of at most 1 GiB, reads them back and writes the completion marker last
    Then an interrupted export never yields a valid archive, a corrupt or newer-format archive is refused with a stable code and restore never overwrites local material (physical media NOT RUN)

  # ---- V4.1 second review remediation (PR 27: F03) ----

  @status:implemented @spec:A106 @spec:§11.5.4 @adr:0031 @test:tests.test_storage_shared_summary.ReviewedTwoSongsSharingOneAssetTests.test_both_protected_report_700_not_1100 @test:tests.test_storage_shared_summary.ReviewedTwoSongsSharingOneAssetTests.test_both_eligible_with_the_whole_closure_report_700_jointly_not_300 @test:tests.test_storage_shared_summary.ReviewedTwoSongsSharingOneAssetTests.test_one_song_alone_frees_only_its_individual_bytes @test:tests.test_storage_shared_summary.SharingCombinationTests.test_shared_between_protected_and_eligible_keeps_the_shared_bytes_protected @test:tests.test_storage_shared_summary.SharingCombinationTests.test_a_retained_draft_outside_the_selection_protects_what_it_shares @test:tests.test_storage_shared_summary.SharingCombinationTests.test_a_disposable_holder_outside_the_backup_is_reported_as_needing_selection @test:tests.test_storage_shared_summary.SharingCombinationTests.test_three_songs_sharing_one_asset @test:tests.test_storage_shared_summary.SharingCombinationTests.test_one_receipt_covering_an_asset_referenced_by_several_songs_counts_it_once @test:tests.test_storage_shared_summary.SharingCombinationTests.test_partial_performance_and_full_project_coverage @test:tests.test_storage_shared_summary.SharingCombinationTests.test_current_and_historical_receipts_are_kept_apart @test:tests.test_storage_shared_summary.SharingCombinationTests.test_a_modified_revision_is_not_in_the_summary @test:tests.test_storage_shared_summary.SharingCombinationTests.test_mixed_selections_never_claim_the_protected_part @test:tests.test_storage_shared_summary.SharingCombinationTests.test_no_physical_byte_is_counted_twice_and_a_failed_backup_offers_nothing @test:tests.test_storage_shared_summary.SharingCombinationTests.test_a_bounded_list_reports_totals_over_every_song_and_says_it_is_truncated
  Scenario: Post-backup totals count each physical asset once
    Given songs that share assets, protected or retained holders outside the selection, several receipts and a bounded song list
    When the post-backup summary is produced and compared with the batch removal plan
    Then protected, jointly reclaimable and needs-other-entities bytes are set based and never summed per song, they agree with the plan for the same eligible selection, a single song frees only its individual bytes and a bounded list reports totals over every song


  # ---- Timing profiles in backup and restore (ADR 0040, 0031, 0037). Planned, none implemented ----------------

  @status:planned @spec:A117 @adr:0040 @adr:0031
  Scenario: A full project backup preserves editable and approved material, timing evidence, profiles, behaviour and gains
    Given a project with retained timing evidence, candidate and approved profiles, layer timing behaviour, provenance and authored gains
    When a full project backup is exported and restored into a clean instance
    Then all of them are present and the approved revisions are byte-identical

  @status:planned @spec:A117 @adr:0040 @adr:0031
  Scenario: A performance backup restores playback without learning recordings or creative engines
    Given a performance backup of a timing-dependent performance
    When it is restored into a clean instance with no creative engine and no learning recordings
    Then the assets, arrangement, effective gains, approved profile revisions, timing and fallback contracts and capability requirements are present and nothing is regenerated

  @status:planned @requires-hardware @spec:A117 @adr:0040 @adr:0031
  Scenario: A restored timing-dependent performance exposes missing capabilities and never substitutes silently
    Given a restored performance that declares a qualified rhythmic reference and an appliance that lacks it
    When the performance is selected
    Then the missing capability is shown, the cue is refused or follows its authored fallback and no different behaviour is substituted

  @status:planned @spec:A117 @adr:0040 @adr:0037
  Scenario: Backup freshness and verification include the timing revisions a revision depends on
    Given a revision that depends on an approved timing profile revision that a backup lacks
    When freshness is evaluated
    Then the backup is not reported as complete for that revision

  @status:planned @spec:A117 @adr:0040 @adr:0036
  Scenario: Persistence format 1 is not silently mutated by timing data
    Given the format 1 store and a fixture carrying a reserved future timing capability
    When it is read by the current release
    Then format 1 is unchanged, an unknown capability is refused with an update message and nothing is rewritten or deleted

  # ---- PR 29 remediation: V4.3 independence (owner decision O5; ADR 0040, Accepted) --------------------------

  @status:planned @spec:A117 @adr:0031 @adr:0037
  Scenario: Export, verification, restore and reclamation need no timing capability
    Given an appliance with no musical clock, no tempo estimator, no rhythmic reference input and no adaptive playback, and no timing ADR accepted
    When a setlist is exported, verified, restored as a copy and an obsolete song is archived
    Then every step works and nothing in the storage contract waits for any timing decision

  @status:planned @spec:A117 @adr:0040
  Scenario: Reserved or unknown timing capability data is preserved, reported and never interpreted
    Given a backup fixture carrying reserved timing capability data this release does not understand
    When it is verified and restored
    Then the data is preserved byte for byte, reported as unsupported, never silently discarded and never interpreted, and persistence format 1 is unchanged

  # PR 30 remediation (F02 to F07). Tests run over REAL temporary store and archive files and SIMULATED media; nothing here is hardware.

  @status:implemented @requires-hardware @spec:A41 @spec:§11.4 @adr:0031 @adr:0036 @test:tests.test_backup_semantic_coverage.SemanticCoverageTests.test_a_performance_backup_never_covers_an_editable_draft_that_shares_its_audio @test:tests.test_backup_semantic_coverage.SemanticCoverageTests.test_unrelated_partial_receipts_are_never_combined_into_a_complete_backup
  Scenario: A performance-only backup never establishes coverage of editable material
    Given a song with an unpublished editable draft and a verified Performance backup of its published revision
    When backup status and the reclamation review are read
    Then the draft is reported unbacked and editing is a capability that would end
    And only a Full backup that matches the draft's structure covers it, and partial receipts are never combined

  @status:implemented @requires-hardware @spec:A40 @spec:§11.4.2 @adr:0031 @adr:0036 @adr:0037 @test:tests.test_backup_published_build.PublishedBuildFidelityTests.test_a_complete_cycle_preserves_the_approved_performance_across_restore_restart_and_a_second_export @test:tests.test_backup_published_build.PublishedBuildFidelityTests.test_an_unknown_required_capability_restricts_readiness_and_is_never_dropped
  Scenario: A performance backup is the immutable published build and survives restore, restart and a later backup
    Given a published build with pinned gains, policy, order and reserved capability metadata
    When it is backed up, restored into a clean library, the store restarted and the result backed up again
    Then the approved semantics are identical, the restored build is never activated, and an unknown required capability keeps readiness restricted

  @status:implemented @requires-hardware @spec:A42 @spec:§11.4 @adr:0031 @adr:0037 @test:tests.test_backup_media_binding.MediumBindingTests.test_unmount_during_the_stream_never_continues_into_the_underlying_directory @test:tests.test_backup_media_binding.MediumBindingTests.test_replacing_the_archive_between_plan_and_execution_voids_the_plan_even_if_valid @test:tests.test_backup_media_binding.MediumBindingTests.test_a_read_only_medium_is_a_restore_source_and_never_a_backup_destination
  Scenario: Archive operations stay bound to the confirmed mounted volume and the confirmed archive
    Given a backup medium that is unmounted, replaced or remounted during an export, or an archive replaced between review and restore
    When the operation continues
    Then nothing is written to the appliance's own storage, finalisation never overwrites, a changed archive voids the plan, and a read-only medium is a restore source but never a destination

  @status:implemented @requires-hardware @spec:A46 @spec:§11.4 @adr:0031 @adr:0036 @test:tests.test_backup_receipt_settlement.ReceiptSettlementTests.test_admission_refusal_of_the_final_receipt_leaks_no_claim_no_pin_and_no_active_attempt @test:tests.test_backup_receipt_settlement.ReceiptSettlementTests.test_reconciliation_records_the_verified_archive_and_only_then_is_it_coverage
  Scenario: A verified archive whose receipt could not be recorded settles every claim and authorises nothing
    Given an export that verified but whose receipt admission was refused or failed
    When the transaction ends
    Then the in-process claim, the protection and the attempt are released on every path and the outcome is reported as unrecorded
    And only an explicit, bounded reconciliation that re-verifies the archive may record it

  @status:implemented @spec:A105 @adr:0023 @adr:0031 @test:tests.test_backup_controller_responsiveness.ResponsivenessTests.test_a_stalled_filesystem_during_a_running_backup_leaves_the_controller_responsive_and_stop_available @test:tests.test_backup_controller_responsiveness.ResponsivenessTests.test_a_stalled_synchronisation_during_release_never_holds_the_lock
  Scenario: Blocked storage or media work never holds the controller arbitration lock
    Given a stalled device scan, a stalled filesystem or a stalled synchronisation
    When status, the authoritative snapshot, physical STOP and a second controller are used meanwhile
    Then each answers promptly and the confirmation semantics are unchanged

  @status:implemented @spec:A105 @adr:0023 @adr:0031 @test:tests.test_backup_controller.HonestCapabilityTests.test_removal_without_a_durable_archive_is_unavailable_and_never_offered
  Scenario: Operations that can only reject are reported unavailable, never offered
    Given the controller capability listing
    When removal without a durable archive is inspected
    Then it is listed as unavailable with its reason and no placeholder success is ever returned

  # PR 30 remediation round 2 (R03 to R07). Simulated media only; nothing here is hardware evidence.

  @status:implemented @spec:A40 @adr:0031 @adr:0036 @adr:0037 @test:tests.test_backup_source_binding.SourceBindingTests.test_a_song_backup_refuses_when_the_song_changes_after_validation @test:tests.test_backup_source_binding.SourceBindingTests.test_a_published_performance_backup_refuses_when_a_newer_build_is_published @test:tests.test_backup_source_binding.SourceBindingTests.test_a_full_backup_with_a_build_refuses_when_newer_editable_material_appears @test:tests.test_backup_source_binding.SourceBindingTests.test_the_attempt_admission_itself_is_fenced_in_the_store
  Scenario: A confirmed backup exports exactly the selection that was confirmed or is refused as stale
    Given a confirmed backup plan for a song, a full project, a published performance or a full project with a build
    When the library, the selection or a published build changes between plan validation and attempt admission
    Then the export is exactly the confirmed selection or the plan is refused as stale, never a different one

  @status:implemented @spec:A40 @adr:0031 @adr:0036 @adr:0037 @test:tests.test_backup_restore_atomicity.AtomicRestoreTests.test_every_crash_boundary_of_the_commit_is_all_or_nothing_after_restart @test:tests.test_backup_restore_atomicity.AtomicRestoreTests.test_a_partial_restore_of_an_ordinary_performance_says_it_did_not_restore_the_performance @test:tests.test_backup_restore_atomicity.CapabilityPreservationTests.test_republishing_the_restored_setlist_keeps_the_unknown_requirement @test:tests.test_backup_restore_atomicity.CapabilityPreservationTests.test_restarting_does_not_clear_it
  Scenario: A restore commits the library and its build together and never loses a required capability
    Given an archive whose build requires a capability this release cannot play
    When it is restored and the process is killed at any point of the commit, or the result is republished, edited, copied, restarted or exported
    Then the library and the build are either both present or both absent, the requirement is preserved, and a partial restore never claims to be the original performance

  @status:implemented @spec:A46 @adr:0031 @adr:0036 @test:tests.test_backup_evidence_durability.UnconfirmedReceiptTests.test_a_receipt_whose_durability_is_unconfirmed_offers_no_removal_and_authorises_none @test:tests.test_backup_evidence_durability.ReconciliationDurabilityTests.test_reconciliation_that_cannot_confirm_its_own_record_is_not_reported_as_success @test:tests.test_backup_evidence_durability.ReconciliationDurabilityTests.test_an_archive_with_the_same_audio_but_different_reserved_metadata_is_not_the_original @test:tests.test_backup_evidence_durability.ReconciliationDurabilityTests.test_an_archive_naming_a_different_build_identity_is_not_the_original @test:tests.test_backup_evidence_durability.FinalMediaDurabilityTests.test_a_failed_final_filesystem_synchronisation_is_not_a_backup
  Scenario: Unconfirmed evidence never authorises removal and reconciliation binds the complete approved performance
    Given a verified archive whose receipt durability is not confirmed, or an interrupted attempt reconciled against an archive
    When the outcome is reported, or the archive's build identity, gains, policy, capabilities or reserved metadata differ
    Then no removal is offered, reconciliation does not report success, and the archive is not taken for the original

  @status:implemented @spec:A42 @adr:0031 @adr:0037 @test:tests.test_backup_media_binding.MediumBindingTests.test_a_synchronised_but_still_mounted_volume_is_never_safe_to_remove @test:tests.test_backup_media_binding.MediumBindingTests.test_safe_to_remove_only_after_the_confirmed_filesystem_was_unmounted @test:tests.test_backup_media_binding.MediumBindingTests.test_a_failed_unmount_is_unknown_not_released @test:tests.test_backup_media_binding.MediumBindingTests.test_a_failed_synchronisation_is_never_reported_as_safe_to_remove
  Scenario: Safe removal is reported only when the confirmed filesystem is no longer mounted
    Given a backup medium that was synchronised
    When release is requested and the deployment can, cannot or fails to unmount it
    Then synchronised, released, absent and unknown are distinct states and only an unmounted confirmed filesystem is safe to remove

  @status:implemented @spec:A105 @adr:0023 @adr:0031 @test:tests.test_backup_controller_responsiveness.ArchivalAndObservationTests.test_a_blocked_metadata_commit_does_not_hold_the_controller_lock @test:tests.test_backup_controller_responsiveness.ArchivalAndObservationTests.test_blocked_physical_reclamation_does_not_hold_the_controller_lock @test:tests.test_backup_controller_responsiveness.ArchivalAndObservationTests.test_a_permanently_stalled_observation_never_accumulates_workers
  Scenario: Archival and reclamation run as the bounded storage job and stalled observation cannot exhaust resources
    Given an archival whose metadata commit or physical reclamation blocks, or a device scan that never returns
    When status, the snapshot, physical STOP and other permitted operations are used and observation is requested repeatedly
    Then each answers promptly, mutual exclusion holds, and the number of observation workers stays bounded

  # PR 30 remediation round 3 (N01 to N05). Simulated media only; nothing here is hardware evidence.

  @status:implemented @spec:A46 @adr:0031 @adr:0037 @test:tests.test_backup_reconcile_integrity.ReconciliationDurabilityTests.test_a_persistent_synchronisation_failure_never_promotes_the_interrupted_receipt @test:tests.test_backup_reconcile_integrity.ReconciliationDurabilityTests.test_a_successful_reconciliation_after_the_failure_is_resolved_records_the_backup @test:tests.test_backup_reconcile_integrity.ReconciliationDurabilityTests.test_a_medium_replaced_during_the_reconciliation_is_not_evidence @test:tests.test_backup_reconcile_integrity.ReconciliationDurabilityTests.test_a_medium_removed_after_the_full_archive_verification_is_not_evidence @test:tests.test_backup_reconcile_integrity.ReconciliationDurabilityTests.test_failure_to_persist_the_reconciled_receipt_leaves_the_attempt_interrupted_and_retryable @test:tests.test_backup_reconcile_integrity.ReconciliationDurabilityTests.test_restart_between_the_interrupted_export_and_the_reconciliation_changes_nothing
  Scenario: Reconciliation enforces the same durability contract as a backup
    Given an export interrupted after finalisation but before filesystem synchronisation
    When reconciliation runs while synchronisation fails, the medium is replaced or removed, or the receipt cannot be persisted
    Then the interrupted receipt and the archive are unchanged, the song is not backed up, nothing is eligible for reclamation, and a later reconciliation succeeds once the cause is resolved

  @status:implemented @spec:A40 @adr:0031 @adr:0036 @adr:0037 @test:tests.test_backup_capability_provenance.ProvenanceExportTests.test_every_scope_and_profile_carries_the_provenance @test:tests.test_backup_capability_provenance.ProvenanceExportTests.test_the_reproduced_cross_library_loss_is_refused_before_any_mutation @test:tests.test_backup_capability_provenance.ProvenanceExportTests.test_restart_does_not_remove_the_restriction @test:tests.test_backup_capability_provenance.FailClosedTests.test_a_damaged_provenance_manifest_refuses_the_export_and_the_publication @test:tests.test_backup_capability_provenance.FailClosedTests.test_conflicting_opaque_metadata_is_never_silently_overwritten @test:tests.test_backup_capability_provenance.ReservedOnlyTests.test_the_reserved_metadata_travels_with_a_song_level_export
  Scenario: Required capability provenance survives song-level backup and is never laundered away
    Given a song that belongs to a published build requiring a capability this release cannot play
    When the song is exported by any profile or scope and restored into another library
    Then the archive carries the requirement and its opaque metadata, a restore that cannot keep them is refused before any mutation, and unknown or conflicting provenance refuses clearly

  @status:implemented @spec:A40 @adr:0036 @test:tests.test_store_restore_ownership.OwnershipTests.test_a_duplicate_retained_build_identity_is_refused_and_the_existing_manifest_survives @test:tests.test_store_restore_ownership.OwnershipTests.test_an_unexplained_manifest_with_the_requested_identity_is_never_deleted_or_replaced @test:tests.test_store_restore_ownership.OwnershipTests.test_residue_that_appears_after_the_check_is_never_replaced_or_removed @test:tests.test_store_restore_ownership.OwnershipTests.test_process_death_after_installation_before_the_catalog_commit_is_all_or_nothing @test:tests.test_store_restore_ownership.AdmissionTests.test_the_manifest_is_admitted_before_it_is_written_and_a_refusal_writes_nothing
  Scenario: A refused restoration never deletes a manifest it did not create and admits its storage first
    Given a restoration whose build identity is already retained or whose manifest name holds unexplained residue
    When the restoration is refused, fails after staging or the process dies before the catalog commit
    Then the pre-existing manifest bytes, catalog and playback integrity are unchanged, the admission was requested before any write, and a retry commits atomically

  @status:implemented @spec:A46 @adr:0031 @adr:0037 @test:tests.test_backup_reconcile_integrity.SemanticIdentityTests.test_an_unpublished_setlist_has_a_semantic_identity @test:tests.test_backup_reconcile_integrity.SemanticIdentityTests.test_a_reordered_unpublished_setlist_is_not_the_original @test:tests.test_backup_reconcile_integrity.SemanticIdentityTests.test_a_changed_setlist_label_is_not_the_original @test:tests.test_backup_reconcile_integrity.SemanticIdentityTests.test_a_receipt_without_a_semantic_identity_is_never_inferred_recoverable @test:tests.test_backup_reconcile_integrity.SemanticIdentityTests.test_an_unchanged_unpublished_archive_reconciles
  Scenario: Every archive scope has a complete reconstruction identity that reconciliation verifies
    Given an interrupted export of an unpublished setlist, a song, a full project or a published performance
    When a replacement archive has the same export id, songs, revisions and audio but another arrangement or label, or the receipt predates the identity
    Then it is not taken for the original and an unchanged archive reconciles

  @status:implemented @spec:A42 @adr:0031 @adr:0037 @test:tests.test_media_removal_state.RemovalStateTests.test_an_unreadable_topology_with_no_mount_root_is_unknown_not_safe @test:tests.test_media_removal_state.RemovalStateTests.test_a_mounted_secondary_partition_is_never_safe @test:tests.test_media_removal_state.RemovalStateTests.test_a_protected_device_is_not_removable_because_no_mount_root_is_known @test:tests.test_media_removal_state.RemovalStateTests.test_a_read_and_unmounted_device_is_safe_only_on_positive_evidence
  Scenario: Unknown device topology is never reported safe to remove
    Given a device whose topology or mount inventory cannot be read, whose identity is ambiguous or which is protected
    When safe removal is asked
    Then the state is unknown and only a readable, unprotected, fully unmounted device is safe to remove

  @status:implemented @spec:A41 @adr:0031 @test:tests.test_backup_media_marking.AcceptanceTests.test_a_blank_volume_is_marked_with_a_marker_the_appliance_recognises @test:tests.test_backup_media_marking.AcceptanceTests.test_the_marked_volume_is_a_usable_backup_target_on_the_appliance @test:tests.test_backup_media_marking.AcceptanceTests.test_an_already_marked_volume_is_reported_and_left_untouched @test:tests.test_backup_media_marking.RefusalTests.test_a_playback_stick_is_never_converted @test:tests.test_backup_media_marking.RefusalTests.test_each_host_volume_is_refused_when_the_selected_volume_is_on_it_and_accepted_when_it_is_not @test:tests.test_backup_media_marking.RefusalTests.test_a_foreign_file_with_the_marker_name_is_never_overwritten
  Scenario: Backup media is prepared outside the appliance by marking an already formatted volume
    Given an exFAT volume named CUE_BACKUP formatted on an ordinary computer
    When the unprivileged marking tool is run on its root
    Then exactly the versioned marker is written, the appliance recognises it as prepared backup media, and a playback stick, the system volume or another file is never touched

  # PR 30 final remediation (P01 to P04). Real temporary files, simulated media, forked-process termination; no hardware evidence.

  @status:implemented @spec:A46 @adr:0031 @adr:0037 @test:tests.test_backup_completion_boundary.OrdinaryBackup.test_removal_after_verification_before_synchronisation @test:tests.test_backup_completion_boundary.OrdinaryBackup.test_removal_during_finalisation @test:tests.test_backup_completion_boundary.OrdinaryBackup.test_replacement_under_the_same_name @test:tests.test_backup_completion_boundary.OrdinaryBackup.test_manifest_replacement @test:tests.test_backup_completion_boundary.OrdinaryBackup.test_completion_marker_replacement @test:tests.test_backup_completion_boundary.OrdinaryBackup.test_media_removal_during_final_validation @test:tests.test_backup_completion_boundary.OrdinaryBackup.test_an_unchanged_archive_completes @test:tests.test_backup_completion_boundary.Reconciliation.test_the_reproduced_removal_before_synchronisation_is_not_a_backup @test:tests.test_backup_completion_boundary.Reconciliation.test_replacement_under_the_same_name_does_not_inherit_the_verification @test:tests.test_backup_completion_boundary.Reconciliation.test_a_later_reconciliation_succeeds_after_the_failure
  Scenario: A backup is verified evidence only if the verified archive is still present at the completion boundary
    Given a backup or a reconciliation whose archive was fully verified
    When the archive is removed, replaced under the same name, or its manifest or completion marker is replaced before the final validation
    Then no verified evidence or removal offer exists, the interrupted receipt is kept, and an unchanged archive completes and a later reconciliation succeeds

  @status:implemented @spec:A40 @adr:0036 @test:tests.test_store_recovery_ownership.RestorationRecoveryTests.test_the_reproduced_competing_file_survives_a_crash_and_recovery @test:tests.test_store_recovery_ownership.RestorationRecoveryTests.test_the_preserved_residue_stays_in_accounting_and_blocks_reuse_of_its_identity @test:tests.test_store_recovery_ownership.RestorationRecoveryTests.test_demonstrably_owned_residue_is_recovered_after_installation @test:tests.test_store_recovery_ownership.RestorationRecoveryTests.test_ownership_evidence_that_did_not_survive_means_the_file_is_preserved @test:tests.test_store_recovery_ownership.RestorationRecoveryTests.test_an_uncertain_catalog_commit_keeps_the_committed_manifest @test:tests.test_store_recovery_ownership.PublicationRecoveryTests.test_publication_preserves_a_competing_file_after_a_crash
  Scenario: Crash recovery removes a manifest only when durable evidence proves the transaction created it
    Given a transaction whose intent names a manifest destination and a process that dies at any boundary
    When a competing file exists at the destination or the ownership evidence did not survive
    Then recovery preserves and reports the file as unexplained residue, never removes it, and removes only what the staged link proves is its own

  @status:implemented @spec:A41 @adr:0031 @test:tests.test_backup_media_marking.StaleConfirmationTests.test_a_replacement_volume_after_confirmation_is_refused @test:tests.test_backup_media_marking.StaleConfirmationTests.test_the_replacement_playback_stick_is_never_marked @test:tests.test_backup_media_marking.StaleConfirmationTests.test_a_replacement_between_the_last_check_and_the_write_cannot_redirect_the_write @test:tests.test_backup_media_marking.StaleConfirmationTests.test_cleanup_after_a_failed_write_never_removes_another_file_with_the_marker_name
  Scenario: External marking is bound to the confirmed volume and never marks a replacement
    Given a volume selected and confirmed for marking
    When another volume, possibly a playback stick, appears at the same path before the write
    Then the replacement is refused or never written, and cleanup removes only a file the run provably created

  # PR 30, last round: payload closure at the completion boundary and one ownership rule for rollback and recovery.

  @status:implemented @spec:A46 @adr:0031 @adr:0037 @test:tests.test_backup_completion_boundary.PayloadOrdinaryBackup.test_every_payload_change_after_verification_prevents_verified_evidence @test:tests.test_backup_completion_boundary.PayloadOrdinaryBackup.test_the_change_is_caught_at_the_other_completion_boundaries_too @test:tests.test_backup_completion_boundary.PayloadOrdinaryBackup.test_the_unchanged_payload_completes_and_the_archive_validates_in_full @test:tests.test_backup_completion_boundary.PayloadReconciliation.test_every_payload_change_after_the_baseline_prevents_reconciliation_and_stays_retryable @test:tests.test_backup_completion_boundary.PayloadReconciliation.test_a_valid_archive_still_reconciles_and_a_failed_attempt_is_retryable
  Scenario: A payload chunk changed after verification never becomes verified backup evidence
    Given a backup or a reconciliation whose archive payload was fully verified
    When a chunk is removed, truncated, replaced, rewritten in place, or a payload directory is removed or replaced before completion
    Then no receipt is verified, no song is backed up, no removal is offered, local material is intact and the attempt is retryable

  @status:implemented @spec:A40 @adr:0036 @test:tests.test_store_rollback_ownership.RestorationRollback.test_a_failure_after_creation_removes_the_demonstrably_owned_manifest @test:tests.test_store_rollback_ownership.RestorationRollback.test_a_replaced_manifest_is_preserved_reported_and_accounted @test:tests.test_store_rollback_ownership.RestorationRollback.test_lost_ownership_evidence_means_ambiguous_residue_is_preserved @test:tests.test_store_rollback_ownership.RestorationRollback.test_a_competing_creation_at_the_destination_is_preserved @test:tests.test_store_rollback_ownership.RestorationRollback.test_a_restart_after_the_rollback_keeps_the_residue_preserved_and_accounted @test:tests.test_store_rollback_ownership.RestorationRollback.test_a_valid_alternative_identity_succeeds_and_the_occupied_one_stays_refused @test:tests.test_store_rollback_ownership.PublicationRollback.test_a_failure_before_creation_removes_nothing_unrelated @test:tests.test_store_rollback_ownership.PublicationRollback.test_a_replaced_manifest_is_preserved_reported_and_accounted @test:tests.test_store_rollback_ownership.PublicationRollback.test_a_valid_alternative_identity_succeeds_and_the_occupied_one_stays_refused
  Scenario: Ordinary rollback removes a manifest only on durable proof of ownership
    Given a restoration or publication that created a manifest and then failed before the commit point
    When the file at the destination was replaced, the evidence was lost, or a competitor created it
    Then the file is preserved, reported as unexplained residue, accounted, and a valid alternative identity succeeds

  # ---- V4T timing persistence in backup and restore (PR 31; Accepted ADR 0043 decides the format) ----------------
  # ADR 0043 was Accepted on 2026-12-28 (architecture only). Existing implemented V4.3 scenarios are unchanged. None of these is implemented.

  @status:implemented @spec:A117 @adr:0043 @adr:0037 @test:tests.test_archive_timing_roundtrip.RoundTripTests.test_a_full_archive_restores_into_a_clean_eligible_instance_and_survives_restart_and_reexport @test:tests.test_archive_timing_roundtrip.FormatSelectionTests.test_a_full_export_of_a_song_with_timing_is_format_2_with_every_block_and_ordinary_assets
  Scenario: A Full project backup carries retained timing knowledge as archive assets
    Given a project with observations, candidates, approved and retired revisions, passage associations and layer material
    When a Full backup is exported, verified by read-back and restored into a clean instance
    Then all of them are present, the approved revisions are byte-identical by digest and the receipt covers the timing documents

  @status:implemented @spec:A117 @adr:0043 @adr:0037 @test:tests.test_archive_timing_roundtrip.PerformanceVersusFullTests.test_a_performance_archive_carries_exactly_the_pinned_revisions_and_no_working_knowledge @test:tests.test_archive_timing_roundtrip.PerformanceVersusFullTests.test_a_performance_archive_pins_the_build_revision_not_the_latest_approved_one @test:tests.test_archive_timing_roundtrip.RoundTripTests.test_a_complete_pinned_performance_restores_as_an_inactive_retained_build_with_its_exact_meaning
  Scenario: A Performance backup carries exactly the pinned approved revisions and nothing that learned
    Given a published performance that pins approved revisions and a store that also holds candidates, observations and unpinned revisions
    When a Performance backup is exported and restored into a clean instance
    Then the pinned revisions, effective gains and capability requirements are present, no candidate, observation, learning recording, estimator data or creative engine is required or carried, and nothing is regenerated

  @status:planned @spec:A117 @adr:0043 @adr:0037
  Scenario: A backup lacking a needed profile revision is never reported as a safe backup of that revision
    Given a verified backup made before the revision a published performance pins was approved
    When backup status and the reclamation review are read
    Then the performance revision is partly or not backed up, removal is not offered, and only a backup whose closure contains the pinned document establishes coverage

  @status:implemented @spec:A117 @adr:0043 @adr:0037 @test:tests.test_v43_golden_compat.GoldenArchiveTests.test_every_golden_archive_opens_fully_verified_with_the_frozen_identities @test:tests.test_v43_golden_compat.GoldenStoreTests.test_verified_backup_receipts_survive_with_their_identities
  Scenario: Existing backup receipts stay valid for songs without timing data
    Given verified V4.3 receipts and a timing-capable release
    When coverage is evaluated for songs with no timing data
    Then every fingerprint equals the V4.3 value and no receipt is invalidated by the upgrade

  @status:implemented @spec:A117 @adr:0043 @adr:0037 @test:tests.test_archive_timing_roundtrip.FormatSelectionTests.test_a_timing_independent_export_from_a_format_2_store_stays_format_1_with_the_v43_key_set @test:tests.test_archive_timing_roundtrip.FormatSelectionTests.test_an_opaque_legacy_adaptive_timing_declaration_is_not_timing_content @test:tests.test_archive_timing_roundtrip.FormatSelectionTests.test_the_frozen_v43_reader_refuses_a_real_format_2_archive_unchanged
  Scenario: Archives are written at the lowest compatible format and never strip dependencies
    Given a format 2 store, an export with no timing data or requirement in scope, and an export whose build pins a timing revision or whose Full scope retains timing evidence
    When each is exported
    Then the first archive is format 1 byte for byte as the V4.3 release writes it, the second is format 2 and carries every dependency, no dependency or metadata is omitted to reach a lower format, and a release that understands only format 1 restores the first and refuses the second before reading the manifest further

  @status:implemented @spec:A117 @adr:0043 @adr:0037 @test:tests.test_v43_golden_compat.GoldenArchiveTests.test_restoring_each_golden_archive_never_activates_or_plays @test:tests.test_v43_golden_compat.GoldenArchiveTests.test_a_restored_archive_reproduces_content_and_pinned_semantics
  Scenario: A timing-capable release restores every earlier supported archive
    Given the committed golden format 1 archive written by the V4.3 release
    When it is restored by the timing-capable release
    Then it restores exactly as before, with no timing data invented and no capability changed

  @status:implemented @spec:A117 @adr:0043 @adr:0037 @test:tests.test_archive_timing_adversarial.StructuralTests.test_unknown_top_level_keys_and_a_foreign_format_are_refused @test:tests.test_archive_timing_adversarial.StructuralTests.test_unknown_timing_block_fields_and_enums_are_refused @test:tests.test_archive_timing_adversarial.StructuralTests.test_oversized_lists_are_refused_by_the_accepted_bounds @test:tests.test_archive_timing_adversarial.StructuralTests.test_hostile_paths_in_asset_names_are_not_followed @test:tests.test_archive_timing_adversarial.DocumentTests.test_a_corrupt_document_is_a_digest_failure @test:tests.test_backup_timing_restore.DocumentRefusalTests.test_an_unsupported_document_schema_refuses_its_song_as_a_unit_and_independent_songs_follow_the_plan @test:tests.test_archive_timing_adversarial.DocumentTests.test_a_refused_song_is_never_partly_restored
  Scenario: A hostile or unsupported timing block is refused before anything is staged
    Given archives with a link, a device entry, an unknown timing key or value, a newer timing schema, a digest or size mismatch, a candidate inside a Performance archive and an oversized timing block
    When each is verified and a restore is planned
    Then each is refused with a stable code before any write, and an unsupported timing schema refuses only the dependent songs as a unit

  @status:implemented @spec:A117 @adr:0043 @adr:0037 @test:tests.test_backup_timing_restore.ConflictTests.test_a_second_restore_of_the_same_archive_is_a_copy_with_new_logical_identities_and_no_overwrite @test:tests.test_backup_timing_restore.ConflictTests.test_an_equal_revision_id_with_a_different_digest_is_a_conflict_never_an_overwrite @test:tests.test_backup_timing_restore.PublishedPerformanceRestoreTests.test_the_restored_build_pins_the_restored_logical_revision_when_the_identity_had_to_change @test:tests.test_archive_timing_roundtrip.RoundTripTests.test_physical_deduplication_survives_while_logical_revisions_stay_distinct
  Scenario: Restore deduplicates revisions by digest and never overwrites a different one
    Given a clean instance, an instance already holding the same revision, and an instance holding a different revision under the same identity
    When the archive is restored into each
    Then the first creates it, the second and the third each receive a new logical identity (the same digest is stored once; a differing revision is never overwritten) with only the restored build's pin rewritten, and no local revision is overwritten

  @status:implemented @spec:A117 @adr:0043 @adr:0037 @test:tests.test_archive_timing_roundtrip.RoundTripTests.test_a_complete_pinned_performance_restores_as_an_inactive_retained_build_with_its_exact_meaning @test:tests.test_backup_timing_restore.NoSideEffectTests.test_the_missing_runtime_capability_is_reported_explicitly
  Scenario: A restored timing-dependent performance without the capability reports it and is never silently reinterpreted
    Given a restored build that pins a profile and a release that cannot play adaptive timing
    When the build is inspected and selected
    Then the missing capability is shown, playback is refused, no free-running substitute is chosen, nothing is activated and no audio starts

  @status:implemented @spec:A117 @adr:0043 @adr:0037 @test:tests.test_backup_timing_restore.NoSideEffectTests.test_a_restore_never_starts_audio_activates_approves_or_promotes @test:tests.test_backup_timing_restore.StoreTransitionTests.test_a_format_1_destination_refuses_the_timing_songs_and_never_enables_timing
  Scenario: Restoring timing knowledge never activates, plays or promotes anything
    Given an archive with candidates, observations and approved revisions
    When it is restored
    Then the selection is unchanged, no audio starts, candidates stay candidates and no profile becomes performance-visible without publication and activation

  @status:implemented @spec:A117 @adr:0043 @adr:0037 @test:tests.test_archive_timing_admission.AtomicRestoreTests.test_the_restore_is_all_or_nothing_at_every_store_boundary_and_a_retry_succeeds @test:tests.test_archive_timing_admission.AtomicRestoreTests.test_a_restore_that_fails_leaves_no_staged_object_behind_and_changes_no_selection @test:tests.test_archive_timing_admission.WriteFailureTests.test_enospc_is_a_failed_attempt_and_never_evidence_for_the_timing_song @test:tests.test_archive_timing_admission.WriteFailureTests.test_removal_of_the_medium_is_an_interrupted_attempt @test:tests.test_backup_timing_reconcile.BoundaryTests.test_a_kill_at_every_durability_boundary_leaves_the_library_unchanged_and_the_attempt_resolvable
  Scenario: An interrupted export or restore of timing data leaves no partial state
    Given an export or a restore of timing documents interrupted at each boundary and by media removal
    When the operation is retried or the store reopened
    Then the archive stays visibly partial or complete, the store holds either all or none of the restored timing records and no earlier receipt, build or selection changed

  @status:hardware @spec:A117 @spec:A46 @adr:0043
  Scenario: Clean-instance restore of a timing-dependent performance on real media and on an appliance without the reference input (NOT RUN)
    Given real removable media holding a Performance backup of a timing-dependent performance and an appliance lacking the qualified reference input
    When the backup is restored and the performance is inspected
    Then the missing capability is shown, the authored fallback or refusal applies, nothing is activated and nothing plays, recorded in ACCEPTANCE

  # ---- PR 31 remediation F03: complete reconstruction identity (planned) ----

  @status:implemented @spec:A117 @adr:0043 @adr:0037 @test:tests.test_backup_timing_reconcile.MatchingTests.test_an_interrupted_timing_backup_is_reconciled_and_covers_exactly_the_song @test:tests.test_backup_timing_reconcile.PerformanceReconcileTests.test_an_unchanged_pinned_performance_reconciles
  Scenario: Timing-aware reconciliation accepts an archive that is exactly the intended export
    Given an interrupted timing-aware backup whose verified archive carries the intended revisions, associations, pins and capability requirements
    When the evidence is reconciled
    Then a verified receipt and the matching coverage are established and the reconstruction identity derived from the source equals the one derived from the archive

  @status:implemented @spec:A117 @adr:0043 @adr:0037 @test:tests.test_backup_timing_reconcile.MatchingTests.test_matching_audio_alone_is_never_enough_a_dropped_timing_record_refuses @test:tests.test_backup_timing_reconcile.MatchingTests.test_a_changed_working_association_refuses @test:tests.test_backup_timing_reconcile.MatchingTests.test_a_changed_coverage_scope_refuses @test:tests.test_backup_timing_reconcile.MatchingTests.test_a_changed_capability_provenance_refuses @test:tests.test_backup_timing_reconcile.MatchingTests.test_a_format_1_archive_of_a_timing_dependent_attempt_refuses @test:tests.test_backup_timing_reconcile.PerformanceReconcileTests.test_a_pinned_performance_attempt_is_reconciled_and_a_pin_difference_refuses @test:tests.test_backup_timing_reconcile.MatchingTests.test_the_documents_of_the_archive_are_read_back_not_just_listed
  Scenario: Reconciliation refuses an archive whose timing pin, association, revision identity or metadata differs
    Given an otherwise valid archive whose document bytes equal the intended export but whose published profile pin, immutable association, logical revision identity, timing metadata or required dependency differs
    When the evidence is reconciled
    Then each case is refused, no verified receipt, no backup coverage and no reclamation authority is established

  @status:implemented @spec:A117 @adr:0043 @adr:0037 @test:tests.test_export_identity_timing.TimingIndependentTests.test_a_timing_independent_identity_is_the_v43_identity_byte_for_byte @test:tests.test_export_identity_timing.TimingIndependentTests.test_an_opaque_legacy_adaptive_timing_declaration_establishes_no_timing_content @test:tests.test_export_identity_timing.TimingIndependentTests.test_timing_support_in_the_store_changes_no_timing_independent_identity @test:tests.test_backup_timing_coverage.FingerprintTests.test_a_song_without_timing_keeps_its_fingerprints_byte_for_byte @test:tests.test_backup_timing_coverage.CoverageTests.test_a_valid_legacy_playback_receipt_keeps_its_meaning_for_unchanged_playback_material @test:tests.test_backup_timing_coverage.CoverageTests.test_a_legacy_full_receipt_never_becomes_full_timing_aware_coverage
  Scenario: Timing-independent exports keep the V4.3 fingerprint and reconstruction identity
    Given verified format 1 receipts and a timing-independent export from a format 2 store
    When fingerprints, identities and coverage are evaluated
    Then they equal the V4.3 values, existing receipts stay valid for what they covered and no legacy receipt acquires timing coverage it never established

  # ---- T0 remediation of review F01 (PR 32, 2026-12-28): backup viability, closure-aware grouping, complete published performances ----
  # Owner decisions D1 to D4 approved; the confirmed bounds and the viability invariant are in ADR 0043 sections 7 and 11. Allocation to work packages:
  # T2 admission (invariant for observations, candidates, approvals, revision changes), T3 publication refusal, T5 planning, grouping, writer and restore,
  # T6 operator-facing messages. All planned; none is implemented and none has a test. Closure arithmetic: docs/INVESTIGATIONS-V4T-T0.md section 8.

  @status:planned @spec:A117 @adr:0043 @adr:0037
  Scenario: Backup viability is judged on the actual unique closure and every archive limit, never on the digest count alone
    Given a selection whose unique closure is within 8192 digests but whose song references, cues or shared digests make the manifest exceed its bound
    When the export is planned
    Then it is refused at planning with the violated limit named, nothing is written and no receipt, coverage or reclamation authority results

  @status:planned @spec:A117 @adr:0043 @adr:0037
  Scenario: A closure of exactly 8192 unique digests is exportable and 8193 is refused at planning
    Given two selections whose unique audio and timing digests total 8192 and 8193
    When both are planned
    Then the first is executable and the second is refused before the writer starts, and the plan never reports an executable selection that the writer will refuse

  @status:implemented @spec:A117 @adr:0043 @adr:0037 @test:tests.test_archive_timing_admission.GroupingTests.test_an_individually_oversized_song_is_named_and_never_offered_as_a_group_of_one
  Scenario: A single song that cannot fit one complete Full archive is named and never silently reduced
    Given a song whose audio and retained timing documents total more than the archive closure limit
    When a Full backup of it is planned
    Then the refusal names the song and the limit, offers no one-song group, omits no timing document or approved material, and states the safe next steps without requesting deletion

  @status:implemented @spec:A117 @adr:0043 @adr:0037 @test:tests.test_archive_timing_admission.GroupingTests.test_a_setlist_that_fits_is_one_group_and_complete @test:tests.test_archive_timing_admission.GroupingTests.test_a_setlist_over_the_plan_limit_is_split_in_its_own_order_and_every_song_is_in_exactly_one_group @test:tests.test_archive_timing_admission.GroupingTests.test_the_planned_groups_are_valid_archives_by_construction
  Scenario: A Full setlist backup that needs several song groups is planned from the actual closures
    Given a setlist of songs of very different sizes sharing audio objects and timing documents
    When a Full backup of the setlist is planned
    Then the songs are grouped in the operator's order by their actual unique closures, every archive is complete for its songs and within every limit, no song is omitted or repeated, and the result is never presented as one backup of the setlist

  @status:planned @spec:A117 @adr:0043 @adr:0037
  Scenario: Grouping by an average closure size is never used
    Given songs where a few are much larger than the average
    When groups are formed
    Then no group exceeds a limit because of the average, and a song that is individually oversized is reported and excluded from every group

  @status:planned @spec:A117 @adr:0043 @adr:0031
  Scenario: Song-scoped archives are never presented as a complete backup of a published performance
    Given a published build whose Performance closure exceeds the archive limits
    When backup status and the reclamation review are read
    Then no receipt covers the build, the song archives are labelled as song backups only, setlist order, pinned timing revisions, gains and capabilities are not claimed, and removal of the build's material is not offered

  @status:implemented @spec:A117 @adr:0043 @adr:0031 @test:tests.test_archive_timing_roundtrip.CoverageAndProvenanceTests.test_a_performance_receipt_of_one_build_does_not_claim_the_scope_of_two @test:tests.test_archive_timing_roundtrip.CoverageAndProvenanceTests.test_receipt_evidence_authorises_only_what_the_archive_reconstructs @test:tests.test_archive_timing_roundtrip.CoverageAndProvenanceTests.test_stated_and_derived_provenance_are_kept_apart_and_survive_the_round_trip
  Scenario: Grouped backups never combine incomplete receipts or weaken capability provenance
    Given several archives that each cover different songs of one setlist
    When coverage is evaluated
    Then each song is judged only on a verified receipt that names its exact pinned revisions and timing documents, receipts are never merged to manufacture complete coverage, and required and reserved capabilities are carried exactly as in V4.3

  @status:planned @spec:A117 @adr:0043 @adr:0037
  Scenario: A legacy published build already beyond the archive limits is refused a backup with guidance
    Given a legacy format 1 published build that is already beyond the archive limits
    When a backup is attempted
    Then it is refused with guidance, the build and its material stay preserved and inspectable, nothing is altered, and the same refusal text never calls any partial backup complete

  @status:planned @spec:A117 @adr:0043 @adr:0037
  Scenario: Destination allocation overhead is accounted conservatively and insufficient space is a safe refusal
    Given a destination whose allocation unit is unknown or larger than the files and fewer free bytes than the allocated requirement
    When an export is planned
    Then the requirement is computed from each file rounded up to the allocation unit or a documented conservative default, the plan is refused with the shortfall, nothing is written, and an archive without its completion marker never provides coverage or reclamation authority

  @status:hardware @spec:A117 @spec:A42 @spec:A46 @adr:0043
  Scenario: Allocation overhead of thousands of small timing documents on real FAT32 and exFAT media (NOT RUN)
    Given real removable media formatted FAT32 and exFAT with default allocation units and an export holding thousands of small timing documents
    When the export is written, verified and restored
    Then the measured allocation overhead is recorded in ACCEPTANCE and the conservative default of ADR 0043 is confirmed or corrected

  # ---- T0 final remediation (PR 32, review F01a and F01b): logical asset records, constraint-specific refusals, one evaluator. Planned; none implemented ----

  @status:planned @spec:A117 @adr:0043 @adr:0037
  Scenario: Logical asset records are a limit independent of unique content digests
    Given several distinct asset identities that name one content digest, so that the unique digests fit and the logical asset records exceed the archive limit
    When the export is planned, written and restored
    Then planning refuses it with the record limit named before anything is written, no identity is collapsed because content matches, and the writer and the restore validator agree with the plan

  @status:planned @spec:A117 @adr:0043 @adr:0037
  Scenario: Every refusal names the constraint that actually binds
    Given selections that exceed, in turn, the recording count, the audio entry count, the project structure bound, several limits at once, and the free space on the destination
    When each backup is planned
    Then each refusal names its own binding constraint or all of them in musical and project terms without digests, manifests or internal identities, keeps the exact value and limit as diagnostics, and never reports a limit that is not binding

  @status:planned @spec:A117 @adr:0043 @adr:0031
  Scenario: Splittable setlists, oversized songs and indivisible performances are kept apart
    Given a setlist that fits only in groups, a setlist containing a song that does not fit alone, and a published performance that does not fit one archive
    When backups are planned
    Then the first yields valid groups, the second names the song and offers no group for it and still groups the others, the third is refused as indivisible, and none is ever called a complete backup of what it does not contain

  @status:planned @spec:A117 @adr:0043 @adr:0037
  Scenario: Planning, admission, writing and restore use one viability evaluator and cannot disagree
    Given an immutable selection at, one below and one above each exact format limit including the manifest bound
    When it is judged by projected-state admission, publication admission, export planning, the writer and restore verification
    Then all five reach the same verdict from the actual format 2 representation, actual chunk counts and sizes and the independent logical record limits, and no best-fit estimate certifies an exact limit

  # ---- V4T T3 staged delivery: a structurally viable future export is not evidence that this release implements it ----

  @status:implemented @spec:A117 @adr:0043 @adr:0037 @test:tests.test_backup_timing_pin_guard.PinnedPerformanceTests.test_a_performance_export_of_the_pinned_build_is_a_format_2_archive_whether_named_active_or_newest @test:tests.test_backup_timing_pin_guard.PinnedPerformanceTests.test_a_full_export_of_the_pinned_build_is_format_2_and_carries_the_pins_and_the_scope_separately @test:tests.test_backup_timing_pin_guard.PinnedPerformanceTests.test_the_store_refuses_an_attempt_for_a_pinned_build_whose_closure_lacks_the_pinned_documents @test:tests.test_backup_timing_pin_guard.PinnedPerformanceTests.test_the_store_accepts_an_attempt_for_a_timing_independent_build_and_for_none @test:tests.test_backup_timing_pin_guard.PinnedPerformanceTests.test_the_pinned_backup_writes_a_verified_format_2_archive_and_a_receipt_that_covers_the_pins @test:tests.test_backup_timing_pin_guard.PinnedPerformanceTests.test_the_worker_refuses_a_confirmation_reviewed_for_another_build @test:tests.test_backup_timing_pin_guard.TimingIndependentUnchangedTests.test_a_timing_independent_performance_backup_of_a_named_plain_build_is_the_v43_format_1_archive
  Scenario: A performance that pins timing is exported as a format 2 archive carrying its pins, never as a format 1 archive
    Given a published build that pins an approved timing revision
    When a Performance or Full backup of that build is planned, confirmed, started or attempted directly at the store
    Then it is written as a format 2 archive that carries the pins and the pinned documents (a Full archive additionally declares its coverage scope separately from the pins), a confirmation reviewed for another build is refused, the store admits an attempt only when its closure carries the pinned documents, and timing-independent backups and restores stay format 1 and unchanged

  # ---- V4T T4 final remediation (PR 38): authoritative scope, one role per digest, and the T5 working-association requirement ----

  @status:implemented @spec:A117 @adr:0043 @test:tests.test_backup_authoritative_scope.Pinned.test_the_review_reproduction_a_full_export_without_its_second_song_and_that_songs_timing @test:tests.test_backup_authoritative_scope.Pinned.test_a_performance_export_without_one_selected_song @test:tests.test_backup_authoritative_scope.Pinned.test_an_export_introducing_an_unselected_song @test:tests.test_backup_authoritative_scope.Pinned.test_duplicate_song_reconstruction_records @test:tests.test_backup_authoritative_scope.Pinned.test_repeated_song_occurrences_keep_occurrences_and_unique_records_distinct @test:tests.test_backup_authoritative_scope.Pinned.test_an_older_build_is_bound_to_its_own_scope_not_to_the_current_editable_setlist @test:tests.test_backup_authoritative_scope.Independent.test_a_published_build_export_that_omits_a_song_is_refused_at_planning_and_nothing_is_written @test:tests.test_backup_authoritative_scope.Independent.test_a_song_selection_that_omits_or_adds_a_song_or_duplicates_a_record_is_refused @test:tests.test_backup_authoritative_scope.Independent.test_confirmation_and_the_first_write_revalidate_the_scope @test:tests.test_backup_authoritative_scope.Independent.test_a_selection_changed_between_planning_and_execution_is_refused
  Scenario: An intended export is bound to the authoritative selection and never defines its own scope
    Given a published build, an unpublished setlist or an operator song selection, and a source that omits a selected song with its timing records, adds an unselected song or duplicates a song record
    When the backup is planned, confirmed or started
    Then the expected songs come from the immutable build, the snapshot setlist or the operator selection, the source is refused before any attempt, receipt or write, and repeated setlist occurrences stay distinct from unique reconstruction records

  @status:implemented @spec:A117 @adr:0043 @test:tests.test_export_document_roles.IncompatibleRoleTests.test_an_observation_and_a_profile_sharing_a_digest @test:tests.test_export_document_roles.IncompatibleRoleTests.test_a_profile_and_an_immutable_revision_document_sharing_a_digest @test:tests.test_export_document_roles.IncompatibleRoleTests.test_incompatible_roles_declared_across_different_exported_songs @test:tests.test_export_document_roles.IncompatibleRoleTests.test_matching_malformed_intent_and_manifest_do_not_reconcile_even_with_a_valid_historical_intent @test:tests.test_export_document_roles.LegitimateSharingTests.test_same_kind_content_shared_across_songs_is_legitimate @test:tests.test_export_document_roles.LegitimateSharingTests.test_the_same_profile_bytes_referenced_by_distinct_logical_revisions
  Scenario: A content digest has one timing document role in an export
    Given a selected timing state in which one digest is declared as an observation, a candidate, a profile or an immutable revision document in incompatible ways, within one song or across songs
    When its reconstruction identity is calculated or an attempted export is reconciled
    Then it is refused as inconsistent by the store's own role invariant, matching malformed intent and manifest do not reconcile, and legitimate same-kind sharing and distinct logical revisions of identical bytes are unaffected

  @status:implemented @spec:A117 @adr:0043 @test:tests.test_backup_timing_restore.HistoricalAssociationTests.test_a_stale_association_is_preserved_as_historical_inactive_knowledge @test:tests.test_backup_timing_restore.HistoricalAssociationTests.test_a_stale_association_in_a_copy_keeps_naming_the_historical_cues_of_the_copy @test:tests.test_backup_timing_restore.HistoricalAssociationTests.test_an_association_whose_meaning_cannot_be_reconstructed_refuses_the_song_and_not_the_independent_one
  Scenario: Restoring a working association never silently adopts, substitutes or drops timing knowledge
    Given a Full archive whose working association refers to a cue that no longer exists in the song structure the archive carries
    When a timing-aware restore is planned and applied
    Then a valid historical association is told apart from malformed state by the timing documents and their portable musical structure, applicable cue identities are remapped faithfully, a stale association is never adopted as valid for the current structure and no other cue is substituted, nothing is dropped merely to finish, material that cannot be reconstructed faithfully is refused conservatively with the reason, approved timing meaning and published pins are preserved, and no restored candidate is approved and no restored build is activated


  @status:implemented @spec:A117 @adr:0043 @test:tests.test_t5_remediation_capabilities.F01Recoverability.test_the_review_reproduction_a_song_only_archive_is_recoverable_and_says_exactly_what_it_carries @test:tests.test_t5_remediation_capabilities.F01Recoverability.test_a_timing_independent_song_with_reserved_metadata_is_covered_only_by_what_carries_it @test:tests.test_t5_remediation_capabilities.F01Recoverability.test_a_legacy_destination_refuses_the_song_and_changes_nothing
  Scenario: A verified archive that cannot be restored faithfully is never complete backup coverage
    Given a song that carries capability provenance (an unsupported required capability or reserved metadata of a retained build that includes it)
    When a song-only archive of it is exported and verified
    Then the receipt stays genuine historical evidence, the plan says the archive is not a complete backup, coverage never reports the song as backed up, no removal authority follows, and an archive that carries the published build restores the provenance exactly without creating any other build

  @status:implemented @spec:A117 @adr:0043 @test:tests.test_t5_remediation_capabilities.F02PublishedPerformanceCapabilities.test_the_review_reproduction_an_unpinned_build_stays_timing_independent @test:tests.test_t5_remediation_capabilities.F02PublishedPerformanceCapabilities.test_a_genuinely_pinned_build_keeps_its_timing_requirement @test:tests.test_t5_remediation_capabilities.F02PublishedPerformanceCapabilities.test_an_independently_stated_timing_requirement_is_not_stripped_without_a_pin @test:tests.test_t5_remediation_capabilities.F02PublishedPerformanceCapabilities.test_inherited_unknown_capability_and_reserved_metadata_are_equivalent_after_restore_and_restart
  Scenario: A restored published performance keeps its own capability requirements
    Given a Full archive that carries working timing knowledge next to a published build
    When it is restored into a clean timing-enabled store and exported again
    Then the build requires what it required before (an unpinned build stays timing-independent, a pinned one keeps adaptive_timing, an independently stated requirement is not stripped), the archive's own requirement for restoring timing knowledge is kept apart and is never inherited by later publications

  @status:implemented @spec:A117 @adr:0043 @test:tests.test_t5_remediation_associations.MeaningTests.test_the_review_reproduction_reordered_cues_with_retained_ids_are_not_current @test:tests.test_t5_remediation_associations.MeaningTests.test_a_cue_moved_within_the_song_keeps_its_id_but_not_its_meaning @test:tests.test_t5_remediation_associations.MeaningTests.test_a_cue_deleted_from_the_current_structure_is_historical_and_reconstructable @test:tests.test_t5_remediation_associations.ProductionPathTests.test_planning_refuses_the_ambiguous_song_as_a_unit_and_independent_songs_follow_the_plan @test:tests.test_t5_remediation_associations.ProductionPathTests.test_the_source_is_refused_before_anything_is_written_when_its_association_cannot_be_reconstructed
  Scenario: A working association is judged by musical meaning and not by identifier membership
    Given a song whose cues keep their identifiers while their order, position or content changed
    When its working association is classified for verification, planning, restoration, inspection or export
    Then it is current only when every cue has one portable meaning across the retained structures, historical and inactive when that meaning is held only by earlier structures, and otherwise unreconstructable: the song is refused as a unit, independent songs are still restored and nothing is inferred from an identifier, a label, a position or shared audio

  @status:implemented @spec:A42 @adr:0043 @test:tests.test_t5_remediation_capacity.RealArchiveTests.test_the_required_capacity_is_never_below_the_allocation_of_the_real_archive @test:tests.test_t5_remediation_capacity.RealArchiveTests.test_planning_and_the_writer_preflight_share_one_estimate @test:tests.test_t5_remediation_capacity.RealArchiveTests.test_the_confirmed_operation_is_bound_to_the_allocation_assumption @test:tests.test_t5_remediation_capacity.RealArchiveTests.test_unavailable_allocation_information_plans_with_the_assumption_and_says_so
  Scenario: Destination capacity is estimated per file at the destination's allocation unit
    Given destinations that report allocation units from 4 KiB to 1 MiB, or none
    When a backup is planned, confirmed and written
    Then every chunk, timing document, manifest and marker is rounded up individually with directories and slack by one estimator, the required capacity is never below the allocation of the real archive, an unreported unit is the documented 128 KiB assumption and is labelled as assumed, a changed unit makes the confirmed plan stale, and an insufficient medium is refused before any archive exists (a simulation, not FAT32 or exFAT qualification)

  @status:implemented @spec:A46 @adr:0043 @test:tests.test_t5_remediation_restore_admission.ReducedLimitTests.test_the_review_reproduction_the_song_limit_is_known_at_planning @test:tests.test_t5_remediation_restore_admission.SelectionTests.test_independent_songs_stay_restorable_and_the_refused_song_is_explicit_in_the_confirmed_plan @test:tests.test_t5_remediation_restore_admission.SelectionTests.test_an_indivisible_performance_that_cannot_be_admitted_is_never_presented_as_recovered @test:tests.test_t5_remediation_restore_admission.FenceTests.test_planning_writes_stages_and_changes_nothing @test:tests.test_t5_remediation_restore_admission.FenceTests.test_execution_still_protects_the_destination_when_the_projection_was_overtaken
  Scenario: Restore planning agrees with the destination's own admission
    Given a destination whose timing, catalog or storage limits would refuse part of an archive
    When the restore is planned read-only and then executed
    Then the plan names the refused songs, the stable reason and the binding constraint, keeps the independent songs, never omits material silently, never presents a performance that cannot be admitted as recovered, and execution still revalidates against the real destination

  @status:implemented @spec:A117 @adr:0043 @test:tests.test_t5_remediation_decisions.GenerationTests.test_a_restore_advances_the_generation_keeps_strict_ordering_and_is_safe_everywhere @test:tests.test_t5_remediation_decisions.RenumberingTests.test_performance_restore_numbers_locally_documents_unchanged_and_says_so @test:tests.test_t5_remediation_decisions.RenumberingTests.test_the_re_exported_logical_record_differs_and_is_never_presented_as_the_original @test:tests.test_t5_remediation_decisions.RenumberingTests.test_a_full_restore_keeps_the_whole_retained_history_and_never_applies_the_relaxation
  Scenario: A restore consumes generations and a Performance restore numbers revisions locally without claiming exactness
    Given an approved revision with a predecessor that a Performance archive does not carry
    When it is restored and exported again
    Then the immutable documents and digests are unchanged, the local record is reported as local numbering and is different evidence from the original, a Full restore keeps the complete history, and the generation advance keeps strict ordering, the generation fences, recovery and selection isolation

  @status:implemented @spec:A46 @adr:0043 @test:tests.test_t5_second_remediation.F06CoverageTracksProvenance.test_a_change_of_reserved_metadata_alone_invalidates_the_claim @test:tests.test_t5_second_remediation.F06CoverageTracksProvenance.test_a_song_only_archive_restores_provenance_independently_and_publication_inherits_it @test:tests.test_t5_second_remediation.F06CoverageTracksProvenance.test_a_song_without_provenance_keeps_every_historical_receipt_valid @test:tests.test_t5_second_remediation.F06CoverageTracksProvenance.test_an_old_performance_backup_does_not_prove_newer_song_provenance @test:tests.test_t5_second_remediation.F06CoverageTracksProvenance.test_grouped_planning_agrees_with_the_individual_recoverability_contract @test:tests.test_t5_second_remediation.F06CoverageTracksProvenance.test_removed_provenance_also_makes_an_older_archive_stale_not_wrongly_current @test:tests.test_t5_second_remediation.F06CoverageTracksProvenance.test_several_retained_builds_with_different_provenance_are_all_applicable @test:tests.test_t5_second_remediation.F06CoverageTracksProvenance.test_the_review_reproduction_a_receipt_goes_stale_when_applicable_provenance_changes @test:tests.test_t5_second_remediation.F07HistoricalPerformanceKeepsItsOwnSemantics.test_a_legacy_destination_refuses_independent_provenance_conservatively_and_changes_nothing @test:tests.test_t5_second_remediation.F07HistoricalPerformanceKeepsItsOwnSemantics.test_a_pinned_build_still_carries_adaptive_timing_and_an_unpinned_one_never_acquires_it @test:tests.test_t5_second_remediation.F07HistoricalPerformanceKeepsItsOwnSemantics.test_a_stated_adaptive_timing_requirement_is_not_stripped_without_pins @test:tests.test_t5_second_remediation.F07HistoricalPerformanceKeepsItsOwnSemantics.test_restore_restart_and_reexport_preserve_the_distinction @test:tests.test_t5_second_remediation.F07HistoricalPerformanceKeepsItsOwnSemantics.test_song_level_provenance_survives_independently_of_the_historical_build @test:tests.test_t5_second_remediation.F07HistoricalPerformanceKeepsItsOwnSemantics.test_the_review_reproduction_the_historical_build_keeps_its_requirements_and_reserved_metadata
  Scenario: Capability provenance is independent, a historical build keeps its own requirements and coverage tracks provenance changes
    Given a Full archive of a build, and then a further retained build that adds a required capability and reserved metadata
    When coverage is read, grouped and individual backup are planned, and the historical build is restored from its archive
    Then the older receipt is stale, grouped and individual recoverability agree, the restored build keeps exactly its own required capabilities and reserved metadata, song-level provenance survives separately and a later publication inherits it

  @status:implemented @spec:A46 @adr:0043 @test:tests.test_t5_second_f08_compat.FrozenReaderOpensWhatThisReleaseWrites.test_a_failed_and_an_interrupted_attempt_also_stay_readable @test:tests.test_t5_second_f08_compat.FrozenReaderOpensWhatThisReleaseWrites.test_a_provenance_bound_song_in_a_legacy_store_keeps_format_1_receipts_and_archives @test:tests.test_t5_second_f08_compat.FrozenReaderOpensWhatThisReleaseWrites.test_every_profile_and_scope_leaves_a_store_the_frozen_reader_accepts @test:tests.test_t5_second_f08_compat.FrozenReaderOpensWhatThisReleaseWrites.test_the_current_reader_restarts_and_the_historical_golden_receipts_are_unchanged
  Scenario: A store that never enabled timing stays readable by the frozen V4.3 reader
    Given a library written by the production path without any timing transition
    When the frozen V4.3 reader inspects its evidence
    Then evidence is readable, receipts are format 1 with no added field and no timing representation appears

  @status:implemented @spec:A46 @adr:0043 @test:tests.test_t5_second_context.ContextEstablishmentTests.test_an_association_that_recorded_no_context_is_never_given_one_retrospectively @test:tests.test_t5_second_context.ContextEstablishmentTests.test_the_context_is_recorded_when_the_association_is_established_and_survives_restart @test:tests.test_t5_second_context.MeaningWithContextTests.test_a_digest_only_meaning_no_retained_structure_shows_is_not_reconstructable @test:tests.test_t5_second_context.MeaningWithContextTests.test_adding_a_cue_at_the_end_keeps_the_association_current @test:tests.test_t5_second_context.MeaningWithContextTests.test_moving_a_passage_target_is_historical @test:tests.test_t5_second_context.MeaningWithContextTests.test_removing_a_cue_is_historical_and_the_record_survives @test:tests.test_t5_second_context.MeaningWithContextTests.test_reordering_cues_with_unchanged_identifiers_makes_it_historical_not_current_and_not_refused @test:tests.test_t5_second_context.MeaningWithContextTests.test_replacing_the_content_of_a_cue_or_reusing_its_identifier_is_historical @test:tests.test_t5_second_context.MeaningWithContextTests.test_the_whole_song_association_needs_no_context @test:tests.test_t5_second_context.ProductionPathTests.test_a_conflict_copy_remaps_local_identities_but_keeps_the_original_meaning @test:tests.test_t5_second_context.ProductionPathTests.test_a_historical_association_is_backed_up_restored_inactive_and_re_exported @test:tests.test_t5_second_context.ProductionPathTests.test_a_performance_archive_carries_no_working_context @test:tests.test_t5_second_context.ProductionPathTests.test_the_context_is_part_of_the_reconstruction_identity
  Scenario: A working association keeps the structure context it was established against
    Given an association established against a structure that is later reordered, edited or has cues added or removed
    When its status is read, and it is backed up, restored and exported again
    Then it is current only while the same meaning holds, historical otherwise and never adopted or deleted, a legacy association without context keeps the conservative classification, and a Performance archive carries no working material

  @status:implemented @spec:A46 @adr:0043 @test:tests.test_t5_third_f09.F09.test_a_full_export_of_a_historical_build_from_a_legacy_store_is_refused_not_merged @test:tests.test_t5_third_f09.F09.test_a_pinned_historical_build_keeps_its_pins_stated_capabilities_and_reserved_metadata @test:tests.test_t5_third_f09.F09.test_full_and_performance_exports_of_the_same_historical_build_agree_on_the_build @test:tests.test_t5_third_f09.F09.test_provenance_affecting_one_song_does_not_touch_the_build_of_two_songs @test:tests.test_t5_third_f09.F09.test_reserved_metadata_alone_is_not_inherited_either @test:tests.test_t5_third_f09.F09.test_restore_restart_and_reexport_keep_the_semantics_exact @test:tests.test_t5_third_f09.F09.test_the_review_reproduction_a_historical_performance_export_keeps_its_own_semantics
  Scenario: The immutable semantics of a published performance take precedence over archive format selection
    Given an older published build and a newer retained build that adds a capability and reserved metadata to the same songs
    When the older build is exported under the Performance profile, or under the Full profile from a store that cannot keep provenance apart, and restored
    Then the restored build keeps exactly its own requirements, stated capabilities, reserved metadata, pins, gains and policy, a representable export stays byte-identical format 1, and an unrepresentable Full export is refused before anything is written

  @status:implemented @spec:A46 @adr:0043 @test:tests.test_t5_third_f10.Reproduction.test_a_digest_only_association_is_not_reconstructable_and_never_complete_coverage @test:tests.test_t5_third_f10.Reproduction.test_reclamation_eligibility_is_withheld_for_the_unrecoverable_form_and_granted_for_the_retained_one @test:tests.test_t5_third_f10.Reproduction.test_the_retained_description_makes_the_meaning_genuinely_recoverable @test:tests.test_t5_third_f10.Representation.test_a_legacy_association_without_context_is_not_given_one_and_keeps_its_conservative_state @test:tests.test_t5_third_f10.Representation.test_a_performance_archive_carries_no_working_context @test:tests.test_t5_third_f10.Representation.test_an_archive_whose_description_does_not_match_its_meaning_is_refused @test:tests.test_t5_third_f10.Representation.test_an_oversized_cue_meaning_is_kept_digest_only_and_never_truncated @test:tests.test_t5_third_f10.Representation.test_conflict_copy_restore_keeps_the_original_meaning_under_remapped_identities @test:tests.test_t5_third_f10.Representation.test_malformed_or_inconsistent_context_is_refused @test:tests.test_t5_third_f10.Representation.test_restart_and_reexport_keep_the_description @test:tests.test_t5_third_f10.Representation.test_the_catalog_admission_measures_the_projected_catalog_with_the_descriptions @test:tests.test_t5_third_f10.Representation.test_the_context_is_part_of_the_reconstruction_identity_and_is_stored_once_per_passage @test:tests.test_t5_third_f10.Representation.test_the_description_is_the_bounded_portable_meaning_independent_of_local_identity @test:tests.test_t5_third_f10.Representation.test_the_retained_description_is_measured_by_the_one_viability_evaluator_and_never_underestimated @test:tests.test_t5_third_f10.Representation.test_where_the_original_structure_is_still_retained_a_digest_alone_suffices
  Scenario: A working association retains the bounded portable meaning it was established against
    Given an association established against an unpublished draft that is then replaced
    When the song is backed up, restored, restarted and exported again, or the association holds only a digest
    Then the retained description makes the meaning recoverable and complete, a digest alone is historical evidence that is never complete coverage or reclamation authority, nothing is invented and nothing is adopted

  @status:implemented @spec:A46 @adr:0043 @test:tests.test_t5_fourth_f13.Reproduction.test_a_legacy_destination_never_receives_the_performance_with_other_requirements @test:tests.test_t5_fourth_f13.Reproduction.test_a_multi_song_build_where_only_one_song_adds_a_requirement @test:tests.test_t5_fourth_f13.Reproduction.test_a_pinned_historical_build_with_a_newer_structural_revision @test:tests.test_t5_fourth_f13.Reproduction.test_backup_coverage_is_complete_and_reconciles @test:tests.test_t5_fourth_f13.Reproduction.test_every_structural_capability_leaves_the_restored_performance_unchanged @test:tests.test_t5_fourth_f13.Reproduction.test_full_and_performance_exports_of_the_same_historical_build_agree @test:tests.test_t5_fourth_f13.Reproduction.test_newer_retained_builds_with_opaque_capabilities_and_reserved_metadata @test:tests.test_t5_fourth_f13.Reproduction.test_planning_and_execution_agree @test:tests.test_t5_fourth_f13.Reproduction.test_restore_restart_and_reexport_keep_the_performance_exact @test:tests.test_t5_fourth_f13.TimingSourceWithoutTimingContent.test_additional_requirements_without_timing_content @test:tests.test_t5_fourth_f13.LegacySource.test_a_representable_full_export_stays_format_1_and_byte_compatible @test:tests.test_t5_fourth_f13.LegacySource.test_the_decision_is_made_from_content_alone @test:tests.test_t5_fourth_f13.LegacySource.test_the_performance_export_of_the_same_build_remains_format_1_and_faithful @test:tests.test_t5_fourth_f13.LegacySource.test_the_review_reproduction_is_refused_for_every_structural_capability
  Scenario: A restored published performance never acquires requirements from the other material its archive carries
    Given a published build and a later retained revision that needs a structural capability (bus routing, composite scheduling, sustained layers or several) which no build publishes
    When the build is exported under the Full or Performance profile and restored, restarted and exported again
    Then the restored performance equals the original in every immutable respect, a timing-capable store writes format 2 stating the two scopes separately, a store that cannot is refused before anything is written with an actionable reason, a representable export stays format 1 and byte-compatible, and backup coverage and reconciliation agree with the format

  # ---- V4T-T6 (2026-12-29): management-facing presentation of backup plans (stable constraint codes; software evidence only) ----
  # No new transport: the data rides the existing inspect.backup_plan view. The Android presentation is V11. Real FAT32 and exFAT allocation stays NOT RUN.

  @status:implemented @spec:A117 @adr:0043 @adr:0037 @test:tests.test_backup_plan_presentation.ExactBoundaries.test_the_closure_boundary_8192_is_viable_and_8193_names_the_dimension @test:tests.test_backup_plan_presentation.ExactBoundaries.test_several_simultaneous_constraints_are_all_reported_with_one_binding @test:tests.test_backup_plan_presentation.ExactBoundaries.test_every_archive_dimension_has_a_stable_code_and_a_description @test:tests.test_backup_plan_presentation.ProductionPlans.test_a_song_over_an_archive_limit_is_oversized_and_another_stick_does_not_help
  Scenario: A plan that cannot be completed names its binding constraint and every other constraint with stable codes
    Given a selection at exactly 8192 and at 8193 unique digests and one that violates several limits at once
    When the plan is presented
    Then the 8193 selection names the violated archive limit with a stable code and an understandable description, all simultaneous constraints are listed with one binding constraint, another USB device is never offered for a limit that is a property of the selection and nothing is written

  @status:implemented @spec:A117 @adr:0043 @adr:0037 @test:tests.test_backup_plan_presentation.ExactBoundaries.test_a_destination_only_shortfall_is_cured_by_a_smaller_selection_or_another_usb_device @test:tests.test_backup_plan_presentation.ExactBoundaries.test_unknown_free_space_is_never_assumed_to_be_enough @test:tests.test_backup_plan_presentation.ExactBoundaries.test_capacity_facts_say_whether_they_are_reported_measured_or_assumed @test:tests.test_backup_plan_presentation.ProductionPlans.test_an_insufficient_destination_reports_the_exact_shortfall_and_writes_nothing @test:tests.test_backup_plan_presentation.ProductionPlans.test_an_assumed_allocation_is_visible_as_conservative @test:tests.test_backup_plan_presentation.ProductionPlans.test_an_executable_plan_has_no_constraints_and_says_where_its_capacity_facts_come_from
  Scenario: Destination capacity is presented as measured, reported or assumed with the exact shortfall
    Given a destination with too little free space, unknown free space, a reported allocation unit and an assumed one
    When the plan is presented
    Then the shortfall in bytes is exact, unknown space is never assumed sufficient, the basis of the free space and the allocation unit is stated, an assumption is marked conservative and the choice of a smaller selection or another USB device is offered only where it can resolve the problem

  @status:implemented @spec:A117 @adr:0043 @adr:0037 @test:tests.test_backup_plan_presentation.GroupedPresentation.test_independent_groups_an_oversized_song_and_the_performance_note @test:tests.test_backup_plan_presentation.GroupedPresentation.test_a_complete_grouping_is_still_not_a_performance_backup @test:tests.test_backup_plan_presentation.ProductionPlans.test_a_full_setlist_over_a_limit_is_explained_with_its_independent_groups @test:tests.test_backup_plan_presentation.ProductionPlans.test_an_oversized_song_in_a_setlist_is_in_no_group
  Scenario: A splittable Full setlist is presented as independent groups and an oversized song is in none
    Given a Full setlist backup that does not fit one archive and a song that cannot fit any single archive
    When the plan is presented
    Then each group is shown as an independently valid Full backup with its own constraints, the oversized song is named in no group with its limits, the plan is never described as a backup of the published performance and nothing is written

  @status:implemented @spec:A117 @adr:0043 @adr:0031 @test:tests.test_backup_plan_presentation.ExactBoundaries.test_a_published_performance_is_indivisible_and_never_offered_a_smaller_selection @test:tests.test_backup_plan_presentation.ExactBoundaries.test_the_unrepresentable_performance_refusal_is_presented_without_inventing_a_plan @test:tests.test_backup_plan_presentation.ExactBoundaries.test_unrecoverable_songs_are_named_and_never_called_a_complete_backup @test:tests.test_backup_plan_presentation.ProductionPlans.test_a_published_performance_plan_is_never_split_and_names_itself_a_performance_backup
  Scenario: A published performance is presented as indivisible and a split is never offered for it
    Given a published performance that cannot be written within the archive contract or exactly as approved, and songs whose archive cannot restore them faithfully
    When the plan is presented
    Then the classification is an indivisible published performance, no smaller selection or grouping is offered, the unrepresentable refusal is stable, unrecoverable songs are named and never called a complete backup, and nothing is written

  @status:implemented @spec:A117 @adr:0043 @test:tests.test_backup_logical_contract.Contract.test_a_full_restore_plan_states_the_kind_of_recovery_and_carries_no_hidden_policy @test:tests.test_backup_logical_contract.Contract.test_a_performance_restore_plan_is_not_a_full_recovery @test:tests.test_backup_logical_contract.Contract.test_a_format_2_archive_without_timing_records_is_distinguished_from_one_with_them @test:tests.test_backup_logical_contract.Contract.test_a_refused_destination_names_the_per_song_reason_and_the_reduced_selection @test:tests.test_backup_logical_contract.Contract.test_a_restore_that_renumbers_says_the_numbering_is_local_and_not_exact @test:tests.test_backup_logical_contract.Contract.test_unrecoverable_material_carries_its_capability_provenance_reason @test:tests.test_backup_logical_contract.Contract.test_association_states_are_exposed_as_distinct_lists_in_the_retention_view
  Scenario: Restore and recoverability plans expose stable logical contracts for a management client
    Given Full and Performance archives, a destination that refused timing, a restore that renumbers and material whose capability provenance the archive cannot carry
    When the restore plan and the backup plan are read
    Then each states the kind of recovery, the per-song outcome with a stable refusal code and kind, the reduced selection, the local and inexact revision numbering and the unrecoverable songs with CAPABILITY_PROVENANCE_NOT_CARRIED or CAPABILITY_PROVENANCE_DIFFERS, and planning changes nothing
