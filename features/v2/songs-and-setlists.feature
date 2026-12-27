# Cue V2 behavioural scenarios: songs shared by setlists, appliance authority, import as source, activation and deletion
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

Feature: Songs, setlists and the appliance library

  @status:planned @spec:A01 @spec:A06 @adr:0017
  Scenario: A stick imports as one-cue songs named after its files
    Given a setlist stick with numbered root files
    When it is imported in prepared-show profile
    Then each file becomes a song with one cue named after the file, in the existing ADR 0002 order
    And the stick is never written

  @status:implemented @spec:A01 @spec:A06 @adr:0017 @test:tests.test_domain_legacy.LegacyAdapterTests.test_every_ordering_fixture_is_represented_in_exactly_the_discovered_order @test:tests.test_domain_legacy.LegacyAdapterTests.test_each_file_becomes_one_song_one_cue_one_layer_one_asset @test:tests.test_domain_legacy.LegacyAdapterTests.test_the_stick_is_only_read @test:tests.test_domain_legacy.LegacyAdapterTests.test_the_adapter_and_the_app_agree_on_the_armed_sequence
  Scenario: Foundation: the legacy adapter represents an existing stick root as one-cue songs in the existing order
    Given the existing discovery of a temporary stick root with numbered, mixed, Unicode and ignored files
    When the legacy adapter represents the discovery result
    Then each file is one song with one cue, one layer and one asset in exactly the discovered order and the stick is only read
    # The adapter is not wired to import or to a prepared-show profile; the scenario above stays planned.

  @status:planned @spec:A06 @spec:§5.1 @adr:0017
  Scenario: Songs are grouped in MANAGEMENT and the grouping survives re-insertion of the same stick
    Given several imported files grouped into one song in MANAGEMENT
    When the identical stick is inserted again
    Then the grouping and any created layers re-attach automatically by content digest and nothing else changes

  @status:planned @spec:A06 @spec:§5.1 @adr:0017
  Scenario: A changed stick is staged and needs an explicit reconcile
    Given a stick with a renamed, replaced, added or removed file
    When it is imported
    Then it is staged, matches are never made by filename alone, and applying it needs an explicit reconcile while idle

  @status:implemented @spec:A06 @spec:§5.1 @adr:0017 @test:tests.test_domain_profiles.ReconcileTests.test_the_same_filename_with_different_bytes_is_never_associated @test:tests.test_domain_profiles.ReconcileTests.test_a_rename_is_matched_by_digest_but_needs_resolution @test:tests.test_domain_profiles.ReconcileTests.test_an_identical_stick_reattaches_automatically @test:tests.test_domain_profiles.ReconcileTests.test_added_and_removed_files
  Scenario: Foundation: logical reconciliation outcomes never associate content by filename alone
    Given fixture listings of a previous and an incoming stick
    When they are reconciled logically
    Then outcomes are unchanged, renamed, replaced, added, removed or ambiguous, matches follow the content digest only and anything but an unchanged stick needs explicit resolution
    # No staging, persistence or reconcile workflow exists; the scenario above stays planned.

  @status:planned @spec:A02 @spec:A25 @adr:0016
  Scenario: Import is allowed in every mode and never interrupts playback
    Given any mode and a cue that may be playing
    When a stick is inserted
    Then it is copied, validated and staged silently, paused while playing, and no cue is interrupted

  @status:planned @spec:A06 @spec:A02 @adr:0017
  Scenario: In prepared show a staged setlist goes live only by explicit apply
    Given the prepared-show profile with an active show
    When a different valid stick is staged
    Then the status shows staged, not applied, and the active show is unchanged until the operator applies it while idle

  @status:implemented @spec:§5.1 @adr:0017 @test:tests.test_domain_remediation.SetlistRepetitionTests.test_a_song_may_be_referenced_twice_in_order_sharing_song_and_assets @test:tests.test_domain_remediation.SetlistRepetitionTests.test_repeats_survive_the_manifest_and_keep_distinct_positions @test:tests.test_domain_remediation.SetlistRepetitionTests.test_the_simulated_sequence_has_one_instance_per_occurrence
  Scenario: Foundation: a setlist may reference the same song more than once, in order
    Given an in-memory setlist that references one song twice
    When it is resolved, serialised in the logical manifest and turned into the simulated cue sequence
    Then the song and its assets exist once, each reference keeps its own position and revision pin, and each occurrence is a separate cue instance
    # Occurrence identity is the position only; no persistent occurrence identifier is defined.

  @status:planned @spec:A06 @spec:§5.1 @adr:0017
  Scenario: A song shared by two setlists is stored once
    Given two setlists with overlapping but not identical songs
    When both are present in the library
    Then shared songs exist once, each setlist keeps its own order, and storage counts the bytes once

  @status:planned @spec:A20 @spec:§5.1 @adr:0017
  Scenario: Setlists follow the latest published revision of each song and drafts never affect them
    Given a setlist containing a song with a published revision and a newer draft
    When the setlist is resolved
    Then the latest published revision is used and the draft has no effect

  @status:implemented @spec:A20 @spec:A25 @adr:0017 @test:tests.test_store_publication.SelectionTests.test_a_newer_publication_never_changes_the_active_show_until_an_explicit_idle_activation @test:tests.test_store_publication.SelectionTests.test_activation_commits_active_and_previous_atomically_and_survives_restart @test:tests.test_store_publication.PublicationTests.test_a_published_build_is_immutable_and_a_second_publication_does_not_touch_it @test:tests.test_store_publication.PublicationTests.test_the_published_build_keeps_the_names_it_was_published_with
  Scenario: The played show is an immutable build resolved at activation
    Given an active show and a newly published revision of one of its songs
    When no activation is performed
    Then the active show is unchanged, including during performance
    And the revision reaches the show only through an explicit activation while idle

  @status:implemented @spec:A20 @adr:0017 @test:tests.test_domain_model.DraftVersusPublishedTests.test_setlist_follows_latest_published_and_ignores_a_newer_draft @test:tests.test_domain_model.BuildTests.test_a_published_revision_after_resolution_does_not_alter_the_resolved_build @test:tests.test_domain_model.BuildTests.test_resolving_a_new_build_does_not_mutate_a_previous_one @test:tests.test_domain_model.SharedSongTests.test_a_song_is_shared_by_several_setlists_without_duplicate_entities @test:tests.test_domain_remediation.PinnedBuildTests.test_a_valid_build_round_trips_exactly @test:tests.test_domain_remediation.PinnedBuildTests.test_a_conflicting_asset_digest_under_the_same_identity_is_refused @test:tests.test_domain_remediation.PinnedBuildTests.test_later_revisions_and_setlist_changes_do_not_affect_a_pinned_build
  Scenario: Foundation: the logical model resolves the latest published revisions into an immutable build
    Given an in-memory library with songs shared by setlists, published revisions and a newer draft
    When a setlist is resolved and a newer revision is published afterwards
    Then the build pins the latest published revisions and assets, ignores drafts, is unchanged by later publication and is serialised only against a library that agrees with every pinned revision and digest
    # Domain values only: no activation, persistence or rollback exists; the scenarios above stay planned.

  @status:planned @spec:A30 @spec:§5.1 @adr:0017
  Scenario: Rehearsing one song uses a temporary setlist on the same engine
    Given a song in the library
    When the operator rehearses it alone
    Then a temporary unsaved setlist of that song is played by the same engine and commands as a concert

  @status:implemented @spec:A06 @spec:§5.1 @adr:0017 @test:tests.test_domain_manifest.RejectionTests.test_duplicate_identities @test:tests.test_domain_manifest.RejectionTests.test_dangling_and_invalid_references @test:tests.test_domain_manifest.RejectionTests.test_invalid_or_ambiguous_ordering @test:tests.test_domain_manifest.RejectionTests.test_invalid_cue_termination_policy @test:tests.test_domain_manifest.RejectionTests.test_an_invalid_manifest_leaves_a_previously_loaded_state_intact @test:tests.test_domain_manifest.RejectionTests.test_unsupported_or_missing_schema_version @test:tests.test_domain_remediation.StrictManifestTests.test_every_string_field_rejects_wrong_types_with_a_structured_error @test:tests.test_domain_remediation.DeepImmutabilityTests.test_mutating_the_input_after_loading_changes_nothing_loaded @test:tests.test_prepared_abort_lifecycle.IdentifierStrictnessTests.test_manifest_loading_applies_the_same_boundary_everywhere
  Scenario: Foundation: the logical manifest contract rejects invalid identities, references, ordering and termination
    Given the minimal versioned logical manifest in its in-memory fixture form
    When a manifest has a missing or duplicate identity, a dangling reference, ambiguous ordering, an invalid termination policy or an unsupported schema version, or a field of the wrong type
    Then loading fails with every violation as a structured error, retains no alias to the input and a previously loaded valid state is unchanged
    # No manifest format, storage or activation is chosen or exists.

  @status:planned @spec:A23 @spec:§5.1 @adr:0017
  Scenario: The setlist stick is never written and created audio is not exported to it
    Given created songs and a connected setlist stick
    When the operator exports or backs up
    Then only a separate, explicitly confirmed device is written and the setlist stick is untouched

  @status:planned @spec:A23 @adr:0020
  Scenario: Deleting a setlist keeps its songs and never removes the active or previous setlist
    Given several setlists sharing songs
    When one is deleted
    Then its songs remain in the library, and the active and the retained previous setlist cannot be deleted

  @status:planned @spec:A23 @adr:0020
  Scenario: Deleting a referenced song is blocked and lists its setlists
    Given a song that setlists reference
    When deletion is requested
    Then it is blocked with the setlists listed, and it can be deleted only after the operator removes it from them in a separate step

  @status:planned @spec:A22 @adr:0020
  Scenario: Only disposable data is reclaimed automatically
    Given abandoned staging, old drafts, an unreferenced imported song without created content, and songs with created or approved content
    When storage is reclaimed
    Then only the disposable items are removed and the created, approved, pinned and referenced ones remain

  @status:planned @spec:A22 @adr:0020
  Scenario: Space exhaustion refuses new work and never removes songs
    Given only protected songs remain
    When a new import, capture or render would not fit
    Then it is refused with the required and reclaimable bytes and no song is removed

  @status:proposed @spec:A100 @spec:§8.10.13 @adr:0034 @adr:0017 @decision:0024
  Scenario: A provisional song draft never appears in a setlist before publication
    Given a provisional song draft created in CREATIVE and an existing setlist
    When the setlist is shown or activated
    Then the draft is not part of it until a song revision is published in MANAGEMENT and added by an explicit setlist operation

  @status:implemented @spec:A100 @spec:§8.10.13 @adr:0034 @adr:0017 @test:tests.test_domain_model.DraftVersusPublishedTests.test_a_provisional_draft_needs_no_name_cue_setlist_or_audio @test:tests.test_domain_model.DraftVersusPublishedTests.test_creating_and_naming_a_draft_never_publishes_or_enters_a_setlist @test:tests.test_domain_model.DraftVersusPublishedTests.test_a_draft_cannot_be_placed_in_a_setlist_before_publication @test:tests.test_domain_manifest.RejectionTests.test_a_draft_in_a_setlist_is_refused
  Scenario: Foundation: a provisional song draft is representable without a name, cue, setlist or audio and never publishes or activates
    Given the in-memory domain model
    When a provisional draft is created, named and edited
    Then it needs no final name, playable cue, setlist or published audio, never becomes published, enters no setlist and activates no build
    # Domain and admission foundation only: no creative authoring workflow or draft persistence exists; the proposed scenario above is unchanged.

  # ---- V4.2 ----

  @status:implemented @spec:A20 @spec:§5.1 @adr:0017 @adr:0036 @test:tests.test_store_library.DurableLibraryTests.test_a_draft_with_cues_persists_across_restart_and_stays_editable_without_being_published @test:tests.test_store_library.DurableLibraryTests.test_published_revision_publication_keeps_earlier_revisions
  Scenario: Retained drafts and earlier published revisions are persisted and a draft never reaches a build
    Given a retained song with a published revision, a newer published revision and a separate provisional draft
    When the appliance restarts and a setlist is published
    Then every revision and the draft are retained, the draft is outside every setlist and build, and earlier revisions stay available to builds that pin them
