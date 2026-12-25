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

  @status:planned @spec:A20 @spec:A25 @adr:0017
  Scenario: The played show is an immutable build resolved at activation
    Given an active show and a newly published revision of one of its songs
    When no activation is performed
    Then the active show is unchanged, including during performance
    And the revision reaches the show only through an explicit activation while idle

  @status:planned @spec:A30 @spec:§5.1 @adr:0017
  Scenario: Rehearsing one song uses a temporary setlist on the same engine
    Given a song in the library
    When the operator rehearses it alone
    Then a temporary unsaved setlist of that song is played by the same engine and commands as a concert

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
