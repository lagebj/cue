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
# Every scenario below is planned and unimplemented; V2 development is authorised (docs/ROADMAP.md, 2026-12-25), which promotes none of them.
# ADR 0031 is Proposed: the archive container and serialization are not decided and no scenario depends on them.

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
