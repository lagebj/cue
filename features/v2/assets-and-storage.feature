# Cue V2 behavioural scenarios: protected assets, automatic bounded storage and recoverable operations
# NOT executed by a BDD framework. Status tags (exactly one per scenario):
#   @status:implemented  behaviour exists; @test tags name the verifying unittest tests (checked by tests/test_v2_features.py)
#   @status:planned      agreed direction; no implementation, no @test tags allowed
#   @status:proposed     depends on an owner decision (@decision:NNNN names the Proposed ADR); not agreed behaviour
#   @status:experimental capability that may be dropped after qualification; never required for playback
#   @status:hardware     qualification on physical hardware (docs/V2-QUALIFICATION.md); a simulated test never satisfies it
# @spec:<ID> links to docs/specs/creative-performance-appliance.md (acceptance row Axx or requirement SP-/AI- IDs).
# Planned, proposed, experimental and hardware scenarios are NOT passing tests and must not be described as such.

Feature: Asset lifecycle, storage bounds, publication, backup and rollback

  @status:planned @spec:A21 @spec:A22 @decision:0020
  Scenario: Writes are admitted against category and global limits
    Given the creative working budget and the global free-space reserve
    When a capture, render or import would exceed either
    Then it is refused with required and reclaimable bytes and committed state is untouched

  @status:planned @spec:A22 @decision:0020
  Scenario: Protected assets are never evicted
    Given active and previous published builds, pinned and approved assets
    When storage pressure forces cleanup
    Then only eligible drafts and staging are reclaimed and new work is refused if none remain

  @status:planned @spec:A21 @decision:0020
  Scenario: Crash or full disk at every boundary leaves the previous build intact
    Given a failure injected at each capture, render, publish and activation boundary
    When the appliance recovers
    Then the old valid build or the fully committed new build is active and no partial content exists

  @status:planned @spec:A22 @decision:0020
  Scenario: Storage growth is bounded over repeated sessions
    Given many imports, takes, candidates and logs
    When the stress run completes
    Then usage stays inside every ceiling and the reserve

  @status:planned @spec:A23 @decision:0020
  Scenario: Deleting a referenced asset is rejected
    Given an asset referenced by a published build
    When deletion is requested
    Then it is rejected with the references listed

  @status:planned @spec:A23 @decision:0020
  Scenario: Explicit backup and restore are verified and never write to the source USB
    Given a selected project and a separate writable backup device confirmed by the operator
    When it is exported and restored into a fresh instance
    Then checksums verify, the source import USB is not written and the restore does not activate or overwrite anything silently

  @status:planned @spec:A20 @decision:0020
  Scenario: Rollback activates the previous valid build while idle
    Given an active build and a valid previous build
    When the operator rolls back while idle
    Then the previous build becomes active without audio

  @status:hardware @spec:A32
  Scenario: Operator-run deployment and rollback keep the original USB workflow
    Given an operator-approved deployment
    When it is deployed and rolled back
    Then the previous release still runs the USB-only workflow and nothing plays or reboots automatically
