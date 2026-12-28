# Cue V2 behavioural scenarios: removable backup-media discovery, preparation and the privilege boundary (V4.3)
# NOT executed by a BDD framework. Status tags (exactly one per scenario), independent dimensions and tag meanings are
# those of features/v2/backup-and-archival.feature.
# Simulation evidence lives in tests/test_media_model.py, tests/test_media_prepare.py and tests/test_media_helper.py (fake
# media system, mocked privileged runner). Media preparation rests on ADR 0042 (Proposed: the privilege mechanism is a new
# architectural decision), so these scenarios are @status:proposed with @decision:0042 until the owner accepts it; the
# simulated tests do not make them implemented and are never hardware evidence. Physical rows are NOT RUN.
# Acceptance-row ownership: the existing rows named below are the nearest owners; new rows for preparation are requested in
# docs/MEDIA-PREPARATION.md ("Traceability") for the owner of the specification.

Feature: Removable backup media discovery and preparation

  @status:proposed @spec:§11.4 @adr:0031 @decision:0042
  Scenario: Inserting a USB device never formats, mounts for writing or imports anything by itself
    Given an idle appliance and any USB storage device
    When the device is inserted, recognised and listed
    Then nothing is erased, partitioned, formatted or written
    And no setlist is imported or activated and no backup or restore starts
    And the device is described only by an opaque media identity, its capacity, filesystem family and role

  @status:proposed @spec:§11.4 @adr:0031 @decision:0042
  Scenario: Media roles are distinct and a marker grants no authority
    Given a setlist stick, prepared backup media, an unprepared stick, a damaged stick and the boot disk
    Then each is classified as its own role
    And a valid Cue marker only recognises prepared media and never makes a protected or ambiguous device eligible
    And a missing or malformed marker does not invalidate compatible media that already holds valid archives
    And a newer marker format is reported as unsupported and preserved

  @status:proposed @spec:§11.4 @adr:0031 @decision:0042
  Scenario: A spare device is prepared only after two distinct confirmations bound to the exact device
    Given an eligible spare USB device and an idle MANAGEMENT session
    When the operator selects "Prepare for backup" and reads the erase warning
    And then confirms "Erase and prepare" for that exact identified device
    Then the appliance revalidates identity and eligibility, prepares an exFAT volume labelled CUE_BACKUP and writes the versioned marker
    And the device is "ready for backup" only after the filesystem and marker are verified
    And preparing does not start a backup and does not claim that former content was securely erased

  @status:proposed @spec:§11.4 @adr:0031 @decision:0042
  Scenario: A confirmation is single use and is voided by any change
    Given a stage-one or stage-two confirmation for a device
    When the device is removed, replaced at the same path, repartitioned, remounted, claimed by an import or a transaction, or the session or control epoch changes
    Or the confirmation is used a second time
    Then execution is refused before anything is changed and a replacement device never inherits it

  @status:proposed @spec:§11.4 @adr:0031 @decision:0042
  Scenario Outline: Protected and ambiguous devices are never prepared
    Given a USB device that is <condition>
    When preparation is requested
    Then it is refused with <code> and nothing is changed
    And the privileged helper re-derives the same refusal independently of the caller

    Examples:
      | condition                               | code                 |
      | the boot device                         | BOOT_DEVICE          |
      | the device holding the durable store    | STORE_DEVICE         |
      | mounted as a system filesystem          | SYSTEM_MOUNT         |
      | an active swap area                     | SWAP_ACTIVE          |
      | an LVM or RAID member                   | LVM_MEMBER           |
      | holding a dependent device              | DEPENDENT_DEVICE     |
      | without an established hardware identity | IDENTITY_AMBIGUOUS  |
      | not a USB device                        | NOT_USB              |
      | the active import source                | IMPORT_SOURCE        |
      | in a backup or restore transaction      | IN_TRANSACTION       |

  @status:proposed @spec:A46 @spec:§11.4 @adr:0031 @decision:0042
  Scenario: Failure, removal and interruption are reported honestly and never resumed
    Given a preparation in progress
    When the helper is unavailable, formatting or verification fails, the device is removed, or the process dies
    Then a refusal before mutation states that nothing was changed
    And a failure after destructive execution began never claims the old content survived or that the device is ready
    And after a restart an interrupted preparation is reported as interrupted and is never resumed automatically

  @status:proposed @spec:§11.4 @adr:0031 @decision:0042
  Scenario: The privileged helper accepts one fixed operation and no commands or paths
    Given the unprivileged Cue core and the separate privileged helper
    When any request names a path, a command, a filesystem, a label or an unknown operation
    Then the helper rejects it unread beyond its bounds
    And only the fixed argument lists of the preparation are ever handed to the runner and no shell is used
    And a helper without privilege or a required utility refuses before any mutation

  @status:proposed @spec:A39 @spec:§11.4 @adr:0031 @decision:0042
  Scenario: Existing archives survive everything except an explicit preparation
    Given prepared media holding valid archives
    When it is inserted, recognised, selected as a backup or restore target and removed safely
    Then no archive is modified or removed and the media is not formatted again

  @status:proposed @spec:§11.4 @adr:0031 @decision:0042
  Scenario: Archive names are generic, portable and independent of the clock
    Given an unreliable or unavailable system clock
    When an archive is named
    Then the name uses the application identity, an optional date, the exported revision and a random identifier
    And the date is replaced by "undated" when the clock is implausible and uniqueness never depends on it
    And an existing archive name is never reused or overwritten

  @status:proposed @spec:§11.4 @adr:0031 @decision:0042
  Scenario: Backup targets are explicit, claimed and revalidated
    Given prepared or compatible media that holds the Cue marker or valid archives
    When a backup or restore claims it as a target
    Then it cannot be prepared, imported from or claimed by another transaction meanwhile
    And its identity and layout are revalidated at transaction boundaries and measured free space and file-size limits are reported
    And safe removal is reported only when the writes were synchronised and nothing changed

  @status:hardware @spec:A42 @spec:§11.4.8 @adr:0031
  Scenario: Real exFAT preparation of designated expendable USB media (NOT RUN)
    Given a designated expendable USB stick and the privileged helper installed on the OptiPlex by the operator
    When the stick is prepared for backup
    Then the volume is exFAT labelled CUE_BACKUP, mounts on Windows, macOS and Linux and fsck is clean

  @status:hardware @spec:A46 @spec:§11.4.8 @adr:0031
  Scenario: Removal during preparation and export on real media (NOT RUN)
    Given designated expendable USB media
    When it is unplugged during preparation and again during an export
    Then the failure is reported honestly and a later full preparation recovers the device

  # PR 30 remediation (F01). Simulated devices and a mock privileged executor only; ADR 0042 stays Proposed.

  @status:proposed @requires-hardware @spec:A42 @spec:§11.4.8 @decision:0042
  Scenario: Destructive steps are bound to a kernel device instance and fenced at every phase
    Given a confirmed stick identified by disk sequence, device number, identity and size
    When it is pulled, replaced or re-enumerated between any two phases of preparation
    Then no later destructive step reaches the replacement, a failed unmount, sync or verification never reports success, and the system, store, import, swap and holder devices are refused independently of the controller
    And unknown or unreadable topology is a refusal

  # PR 30 remediation round 2 (R01, R02). ADR 0042 stays Proposed; destructive preparation is disabled in code.

  @status:proposed @requires-hardware @spec:A42 @spec:§11.4.8 @decision:0042
  Scenario: A replacement after the final confirmation can never be formatted
    Given a final destructive confirmation consumed for one device instance
    When a device with the same identity, capacity and media id but another kernel disk sequence appears before staging, job admission, the manager or the privileged request
    Then the preparation is refused as changed at that handoff and no privileged request or destructive step runs

  @status:proposed @requires-hardware @spec:A42 @spec:§11.4.8 @decision:0042
  Scenario: The destructive path is closed by an enforced capability gate
    Given the helper's qualification constant is unset
    When any preparation is requested, whatever the configuration or request carries
    Then the helper refuses before probing and the appliance never offers preparation

  @status:hardware @spec:A42 @spec:§11.4.8 @adr:0031
  Scenario: Kernel binding of mkfs, mount and the marker on real media (NOT RUN)
    Given designated expendable USB sticks and the helper installed by the operator
    When a stick is pulled and replaced between a fence and each utility's open
    Then the real platform behaviour is recorded before the gate may be opened
