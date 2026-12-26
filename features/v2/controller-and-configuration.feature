# Cue V2 behavioural scenarios: typed controller protocol, link loss and staged YAML configuration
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

Feature: Dedicated controller lifecycle and validated configuration

  @status:planned @spec:A26 @adr:0023
  Scenario: Phone disconnection never changes playback
    Given a cue is playing and a controller (simulated, or the real phone) is connected
    When the controller link disconnects or stalls
    Then playback and pedal STOP continue and status is UNKNOWN until a fresh snapshot arrives

  @status:planned @spec:A26 @adr:0023
  Scenario: Stale, duplicated, reordered and malformed controller messages are rejected
    Given a controller session
    When messages are replayed, reordered, oversized or malformed
    Then they are rejected with stable codes and no command executes

  @status:planned @spec:A26 @adr:0023
  Scenario: Reconnect creates a new session and no queued command runs
    Given commands queued before a disconnect
    When the phone reconnects
    Then old commands are invalid, authoritative state is read fresh and no GO is retried

  @status:implemented @spec:A26 @spec:§10.3 @test:tests.test_presentation.FreshnessTests.test_stale_state_never_presents_ready_or_playing @test:tests.test_presentation.FreshnessTests.test_replayed_or_reordered_messages_do_not_refresh @test:tests.test_presentation.AcceptedStateOrderingTests.test_reordered_older_message_never_replaces_the_newest_accepted_state @test:tests.test_presentation.FreshnessHistoryTests.test_replay_of_a_stale_snapshot_after_garbage_does_not_revive_it @test:tests.test_presentation.DecodeTests.test_invalid_payloads @test:tests.test_presentation.DecodeTests.test_unsupported_schema_version_is_incompatible_not_invalid @test:tests.test_presentation.FreshnessTests.test_incompatible_version
  Scenario: The v1 read-only status contract is compatible and fails safe
    Given a consumer of the v1 status file
    When the file is stale, replayed or reordered, malformed or of an unsupported schema version
    Then stale status is never live or ready, replayed or reordered messages do not refresh it, malformed payloads are invalid and unsupported versions are incompatible

  @status:hardware @spec:A27 @adr:0026
  Scenario: The dedicated ZenPad survives startup, reconnect and sustained charging at 2 m and 10 m
    Given the qualified management device (ZenPad P01Z) and cable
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

  @status:proposed @spec:A83 @spec:§10.4 @decision:0023
  Scenario: Creative operations are admitted only in CREATIVE and refused elsewhere with stable reasons
    Given the operation admission matrix
    When selecting a source, editing layers, locking, changing musical context, generating or auditioning is requested in PERFORMANCE or MANAGEMENT
    Then each request is refused with a stable reason code and nothing changes
    And the same request in CREATIVE is validated and admitted

  @status:proposed @spec:A83 @spec:§10.4 @decision:0023 @decision:0033
  Scenario: Provisioning, removal and replacement of instruments and synthesis assets need MANAGEMENT while idle
    Given an installed instrument and an installed synthesis engine
    When provisioning, removal or replacement is requested in CREATIVE, in PERFORMANCE or while a cue is active
    Then it is refused with a stable reason code and the installed assets are unchanged
    And in MANAGEMENT while idle the consequences are shown before the operator confirms

  @status:proposed @spec:A83 @spec:§10.4 @decision:0023
  Scenario: Read-only inspection authorises no mutation
    Given a controller session that may inspect the catalogue, the layers, the context and storage
    When it sends a mutating command that the matrix does not admit in the current mode
    Then the command is refused and the earlier inspection granted no right to mutate

  @status:proposed @spec:A83 @spec:§10.4 @decision:0023
  Scenario: No controller or transport offers a path around appliance-side validation
    Given the terminal, the keyboard adapter and the simulated management device
    When the same command with an invalid identity, a stale revision or an unsupported capability is sent through each
    Then each is refused identically by the appliance with the same stable reason code
    And a control hidden or disabled on the device is never the enforcement

  @status:proposed @spec:A83 @spec:§10.4 @decision:0023
  Scenario: Default deny does not exclude operations authorised elsewhere
    Given the operation admission matrix and the existing authorised operations GO, STOP, navigation, import, export, restore, settings and diagnostics
    When one of those operations is requested in a mode where its own contract admits it
    Then it is admitted under its own admission rules and the matrix neither refuses nor re-admits it
