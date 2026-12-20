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

  @status:planned @spec:A21 @spec:A22 @adr:0020
  Scenario: Writes are admitted against category and global limits
    Given the creative working budget and the global free-space reserve
    When a capture, render or import would exceed either
    Then it is refused with required and reclaimable bytes and committed state is untouched

  @status:planned @spec:A20 @spec:A21 @spec:§5.2 @adr:0020
  Scenario: A prepared show is not activated until its assets are protected and recoverable
    Given a published build whose dependency closure is incomplete, unverified or not protected
    When activation is requested while idle
    Then it is refused with the missing precondition and the active build is unchanged

  @status:planned @spec:A22 @spec:§11.1 @adr:0020
  Scenario: The USB cache is accounted inside the shared storage policy
    Given the existing USB cache and creative data
    When admission is evaluated
    Then the cache is counted once as a category, the global free-space reserve applies and existing cache settings keep their meaning

  @status:planned @spec:A22 @adr:0020
  Scenario: Protected assets are never evicted
    Given active and previous published builds, pinned and approved assets
    When storage pressure forces cleanup
    Then only eligible drafts and staging are reclaimed and new work is refused if none remain

  @status:planned @spec:A21 @adr:0020
  Scenario: Crash or full disk at every boundary leaves the previous build intact
    Given a failure injected at each capture, render, publish and activation boundary
    When the appliance recovers
    Then the old valid build or the fully committed new build is active and no partial content exists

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

  @status:planned @spec:A20 @adr:0020
  Scenario: Rollback activates the previous valid build while idle
    Given an active build and a valid previous build
    When the operator rolls back while idle
    Then the previous build becomes active without audio

  @status:hardware @spec:A32
  Scenario: Operator-run deployment and rollback keep the original USB workflow
    Given an operator-approved deployment
    When it is deployed and rolled back
    Then the previous release still runs the USB-only workflow and nothing plays or reboots automatically
