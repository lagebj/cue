# Cue V2 behavioural scenarios: typed controller protocol, link loss and staged YAML configuration
# NOT executed by a BDD framework. Status tags (exactly one per scenario):
#   @status:implemented  behaviour exists; @test tags name the verifying unittest tests (checked by tests/test_v2_features.py)
#   @status:planned      agreed direction; no implementation, no @test tags allowed
#   @status:proposed     depends on an owner decision (@decision:NNNN names the Proposed ADR); not agreed behaviour
#   @status:experimental capability that may be dropped after qualification; never required for playback
#   @status:hardware     qualification on physical hardware (docs/V2-QUALIFICATION.md); a simulated test never satisfies it
# @spec:<ID> links to docs/specs/creative-performance-appliance.md (acceptance row Axx or requirement SP-/AI- IDs).
# Planned, proposed, experimental and hardware scenarios are NOT passing tests and must not be described as such.

Feature: Dedicated controller lifecycle and validated configuration

  @status:planned @spec:A26 @decision:0023
  Scenario: Phone disconnection never changes playback
    Given a cue is playing and the phone is connected
    When the phone disconnects or the transport stalls
    Then playback and pedal STOP continue and status is UNKNOWN until a fresh snapshot arrives

  @status:planned @spec:A26 @decision:0023
  Scenario: Stale, duplicated, reordered and malformed controller messages are rejected
    Given a controller session
    When messages are replayed, reordered, oversized or malformed
    Then they are rejected with stable codes and no command executes

  @status:planned @spec:A26 @decision:0023
  Scenario: Reconnect creates a new session and no queued command runs
    Given commands queued before a disconnect
    When the phone reconnects
    Then old commands are invalid, authoritative state is read fresh and no GO is retried

  @status:implemented @spec:A26 @spec:§10.3 @test:tests.test_presentation.FreshnessTests.test_incompatible_version @test:tests.test_presentation.DecodeTests.test_invalid_payloads
  Scenario: The v1 read-only status contract remains compatible and fails safe
    Given a consumer of the v1 status file
    When the file is stale, replayed or malformed
    Then readiness is never shown as live or ready

  @status:hardware @spec:A27 @decision:0023
  Scenario: The dedicated S10 survives startup, reconnect and sustained charging at 2 m and 10 m
    Given the qualified phone and cable
    When the rehearsal-length workload runs and the phone is reconnected
    Then power and data hold and recovery from depletion is documented

  @status:planned @spec:A24
  Scenario: Settings are staged, validated, applied atomically and reversible
    Given the appliance is idle in MANAGEMENT
    When a valid change is staged and applied, then another invalid or conflicting change is attempted
    Then the valid change survives a restart and can be rolled back, and the invalid one is rejected

  @status:planned @spec:A24
  Scenario: Settings cannot change a playing cue or disable safeguards
    Given a cue is playing
    When a settings change is requested
    Then it is rejected, and no setting can disable the free-space reserve, command validation or safe boot

  @status:planned @spec:A29
  Scenario: Diagnostics, exports and logs contain no unapproved paths or secrets
    Given a malformed USB, backup or message
    When it is rejected and reported
    Then the published text contains no absolute path, serial or credential

  @status:hardware @spec:A31
  Scenario: Offline concert dry run with the phone disconnected
    Given the full rig with no network, keyboard or monitor
    When repeated GO and STOP are performed with external FX on Bus B and the phone unplugged
    Then the show plays normally and the appliance shuts down cleanly
