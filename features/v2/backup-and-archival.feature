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
# Scenarios tagged implemented cover only the V4.1 evidence and review contracts over simulated inventory; export and restore scenarios are planned and unimplemented; V2 development is authorised (docs/ROADMAP.md, 2026-12-25), which promotes none of them.
# ADR 0031 was accepted as a contract on 2026-12-26; the archive architecture is ADR 0037 (Accepted 2026-12-26, unimplemented, V4.3); planned scenarios depend on it, implemented ones do not.

Feature: Setlist export, archival and restoration

  @status:planned @spec:A39 @spec:§11.4 @adr:0031
  Scenario: Export a USB-only setlist without modifying the original import device
    Given an active setlist imported from a root-only USB stick
    And a separate writable backup device selected and confirmed by the operator
    When the setlist is saved to the backup device while idle
    Then the archive verifies and a receipt records the exported revision and profile
    And the original import stick is byte-for-byte unchanged and was never mounted writable
    And restoring the archive reproduces the same cues in the same order

  @status:planned @spec:A40 @spec:§11.4.2 @adr:0031
  Scenario: Export a composite setlist of imported and generated stereo audio
    Given a published setlist with imported audio and approved generated stereo assets
    When it is exported
    Then the archive holds the finite approved assets, the cue and layer structure and the deterministic playback instructions
    And an indefinite layer is a finite asset with instructions, not a long rendered recording

  @status:planned @spec:A41 @spec:§11.4.2 @adr:0031
  Scenario: Buses, loops, timing, gain and stereo placement survive a round trip
    Given a composite cue with independent Bus A and Bus B, offsets, loop regions, crossfades, STOP behaviour, pinned gains and authored placement
    When it is exported and restored
    Then the restored playback instructions and asset digests are identical to the exported revision
    And simulated playback of the restored cue equals simulated playback of the original

  @status:planned @spec:A42 @spec:§11.4.8 @adr:0031 @requires-hardware
  Scenario: A performance backup restores into a clean instance without creative components
    Given a performance backup and a clean compatible Cue instance with no AI, synthesis, rendering, network or original stick
    When it is restored and then activated explicitly while idle
    Then the approved revision plays with the original cue order, buses and stop behaviour
    And no component needed only for creation is required

  @status:planned @spec:A43 @spec:§11.4.8 @adr:0031
  Scenario: A full project backup restores and creative editing continues
    Given a full project backup with recipes, retained sources and an editable arrangement
    When it is restored into a clean instance
    Then the operator can author a new revision from the restored arrangement
    And the restored published revision is not altered

  @status:planned @spec:A44 @spec:§11.4.8 @adr:0031
  Scenario: A single song is exported and restored into another setlist
    Given a song exported on its own
    When it is restored and added to a different setlist
    Then its identity, cues and playback semantics are preserved
    And no unrelated song is restored or modified

  @status:planned @spec:A45 @spec:§11.4.4 @adr:0031
  Scenario: Export is refused when the target capacity is insufficient
    Given a selected backup device whose free space cannot hold the asset closure and overhead
    When the operator confirms an export
    Then it is refused before anything is written
    And the required and available bytes are shown

  @status:planned @spec:A46 @spec:§11.4.4 @adr:0031 @requires-hardware
  Scenario: USB removal during export leaves local content undamaged
    Given an export in progress
    When the backup device is removed, a write fails or the target fills
    Then the export ends as failed and the partial archive is marked incomplete and never presented as a valid backup
    And local assets, published builds and earlier verified receipts are untouched

  @status:planned @spec:A47 @spec:§11.4.8 @adr:0031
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

  @status:planned @spec:A48 @spec:§11.4.6 @adr:0031
  Scenario: Assets referenced by protected revisions cannot be deleted or archived
    Given assets used by the active or previous published revision, a pinned asset and a pending transaction
    And a verified export that covers them
    When deletion or archival is requested
    Then it is refused with the protecting references listed

  @status:planned @spec:A49 @spec:§11.4.6 @adr:0031
  Scenario: Archiving an obsolete song reclaims only unreferenced bytes
    Given an obsolete song that shares some assets with a song in a protected revision
    And a verified export of the song
    When the operator archives it after reviewing the consequences
    Then only bytes with no remaining protected reference are removed
    And the reclaimable figure shown beforehand equals the bytes actually freed

  @status:planned @spec:A49 @spec:§11.4.6 @adr:0031
  Scenario: Archiving a song with created content and no backup needs a doubled confirmation
    Given an unprotected song with created or approved content and no verified export of its current revision
    When archival is requested
    Then the consequences are shown and a first confirmation is required
    And a separate warning states that no backup exists and the removal cannot be undone, and a second confirmation is required
    And nothing is removed unless both are given against an unchanged revision
    And Save setlist to USB is offered from the warning

  @status:planned @spec:A48 @spec:A49 @spec:§11.4.6 @adr:0031
  Scenario: The doubled confirmation never overrides protection
    Given a song used by the active or previous published revision and no verified export
    When archival or deletion is confirmed twice
    Then it is refused with the protecting references listed

  @status:planned @spec:A50 @spec:§11.4.5 @adr:0031
  Scenario: An edited song is modified since its last verified export
    Given a song with a verified export receipt
    When the song is edited and republished
    Then the new revision shows as modified since last verified export
    And it does not inherit the older revision's backup evidence
    And the display summarises how many songs changed since the last verified backup

  @status:planned @spec:A51 @spec:§12 @adr:0031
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

  @status:planned @spec:A52 @spec:§4.1 @adr:0031
  Scenario: Export, restore and destructive operations are refused during performance
    Given a cue that is STARTING, PLAYING or STOPPING, or PERFORMANCE mode
    When export, restore, archival or removal is requested
    Then it is refused with a stable reason code
    And no audio starts and the armed cue is unchanged

  @status:planned @spec:A52 @spec:§4.1 @adr:0031
  Scenario: An operation in progress blocks entering PERFORMANCE
    Given an export in progress in MANAGEMENT
    When the operator requests PERFORMANCE
    Then the transition waits for a safe finish or cancellation or fails without arming uncertain playback

  @status:planned @spec:A53 @spec:§11.4.8 @adr:0031
  Scenario: A previously archived song is restored and plays as approved
    Given a song archived locally after a verified export
    When it is restored from the archive
    Then it reproduces its approved playback behaviour
    And a newer local revision of the same song is never overwritten
    And an identity or revision conflict is resolved by an explicit operator choice

  @status:planned @spec:A54 @spec:§11.4.4 @adr:0031
  Scenario: Export under local SSD pressure keeps the free-space reserve
    Given local free space near the minimum reserve
    When an export is started
    Then it completes without a large local temporary copy and without violating the reserve
    And if it cannot, it is refused before writing

  @status:planned @spec:A55 @spec:§11.4.3 @adr:0031
  Scenario: A backup device never replaces the active setlist
    Given an active setlist and a backup device carrying an archive
    When the device is inserted, restored from or removed
    Then the active setlist, armed cue and playback state are unchanged and no audio starts
    And the device is never imported as a setlist stick

  @status:planned @spec:A55 @spec:§5.1 @adr:0031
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
