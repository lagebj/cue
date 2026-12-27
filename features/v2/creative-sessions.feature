# Cue V2 behavioural scenarios: creative sessions, planned and exploratory capture, deferred generation and recovery
# NOT executed by a BDD framework. See docs/specs/README.md for the status tags. Every scenario here is @status:proposed (the governing ADR is Proposed) or @status:hardware;
# none is implemented, hardware-qualified or passing. Owner-directed refinement of 2026-12-25 (spec sections 8.10 and 8.11).

Feature: Song-level creative sessions and multi-cue authoring

  @status:proposed @spec:A86 @spec:§8.10.2 @decision:0024
  Scenario: A planned multi-cue creative session is created before rehearsal
    Given CREATIVE mode and a song
    When the operator creates a session with four cue slots named Intro, Heavy section, Interlude and Outro with optional intent
    Then the session holds four ordered slots with stable identities and capture status
    And no slot is a playable cue and the session is neither approved nor published

  @status:proposed @spec:A86 @spec:§8.10.2 @decision:0024 @adr:0017
  Scenario: Session concepts extend the domain model without duplicate entities
    Given a session, a cue slot, a capture, a take and a candidate
    When their relationships are inspected
    Then a take is a capture filed under a slot or passage, a candidate is generated rather than recorded, and the session owns no audio of its own

  @status:proposed @spec:A87 @spec:§8.10.3 @decision:0024
  Scenario: Successive slots are captured with GO and STOP
    Given an armed planned session with the first slot armed
    When the operator presses GO then STOP, and GO then STOP again
    Then each STOP finalises and retains one capture for its own slot

  @status:proposed @spec:A87 @spec:§8.10.3 @decision:0024
  Scenario: The next slot is armed without initiating capture
    Given the sequential capture workflow is explicitly selected
    When STOP finishes the capture of one slot
    Then the next slot is armed and nothing is recorded, auditioned or played until the next GO
    And the controller shows the armed slot and what the next pedal action does

  @status:proposed @spec:A87 @spec:§8.10.3 @decision:0024
  Scenario: Completing a planned session does not wrap or create cues
    Given the last planned slot has been captured
    When the sequence is complete
    Then the session indicates completion, does not wrap to the first slot, creates no cue
    And waits for an explicit continue, repeat a slot or enter review

  @status:proposed @spec:A87 @spec:A88 @spec:§8.10.5 @decision:0024
  Scenario: An earlier slot can be repeated as a new take
    Given a captured first slot and an armed earlier slot
    When the operator captures again
    Then a second take is added to that slot and the first take is untouched

  @status:proposed @spec:A88 @spec:§8.10.4 @decision:0024
  Scenario: Exploratory capture uses deterministic temporary labels over stable identities
    Given an exploratory session
    When three GO and STOP cycles complete
    Then passages are labelled Passage 01, Passage 02 and Passage 03 and each has a stable identity independent of its label

  @status:proposed @spec:A88 @spec:§8.10.4 @decision:0024
  Scenario: Capture needs no atmospheric intent, name, instrument, scale or recipe
    Given an exploratory session with no song name, instrument, description, key or recipe
    When the operator captures a passage
    Then the capture succeeds and is retained as a passage pending configuration

  @status:proposed @spec:A88 @spec:§8.10.4 @decision:0024
  Scenario: Passages are named and associated after a jam
    Given several retained passages
    When the operator renames one, creates a cue from another and associates a third with an existing cue as an alternative take
    Then the passages keep their stable identities and no section name such as verse or chorus is inferred without confirmation

  @status:proposed @spec:A88 @spec:§8.10.5 @decision:0024
  Scenario: Previous takes are preserved
    Given a slot with two takes and a preferred capture chosen for generation
    When a third take is captured or an alternative is generated
    Then no take is replaced or deleted silently

  @status:proposed @spec:A88 @spec:§8.10.4 @decision:0024
  Scenario: An interrupted or failed capture creates no successful take
    Given a capture in progress
    When it is interrupted by input loss or a storage failure
    Then no capture is exposed as valid and the session lists the failed attempt without audio

  @status:proposed @spec:A89 @spec:§8.10.6 @decision:0024
  Scenario: Creative intent is inherited and overridden song, cue, layer
    Given a song default of dark, sparse and mournful and an intro override of fragile, distant and unsettling
    When the effective intent of the intro and of a cue without override is resolved
    Then the intro uses its override, the other cue the song default, and an explicit layer setting refines either

  @status:proposed @spec:A89 @spec:§8.10.6 @decision:0024
  Scenario: Changing inherited intent never alters rendered or published audio
    Given rendered layers, a locked layer and a published cue that inherited a song default
    When the song default changes
    Then no rendered stem, locked layer or published build changes
    And the affected drafts are surfaced and regenerate only when the operator requests it

  @status:proposed @spec:A90 @spec:§8.10.7 @decision:0024
  Scenario: Deferred generation does not block successive captures
    Given a session with the deferred rendering policy
    When the operator finishes several captures in a row
    Then each STOP only finalises and retains the capture and no heavyweight analysis or synthesis starts

  @status:proposed @spec:A90 @spec:§8.10.7 @decision:0024
  Scenario: Immediate generation serves work on one cue
    Given a session with the immediate rendering policy and a selected offline recipe
    When the capture is finalised
    Then the selected offline analysis and render may be requested for that cue and nothing plays when it finishes

  @status:proposed @spec:A90 @spec:§8.10.7 @decision:0024
  Scenario: The rendering policy is explicit and visible
    Given a multi-cue session
    When the session is shown
    Then its rendering policy is displayed and deferred is the proposed default

  @status:proposed @spec:A90 @spec:§8.10.7 @decision:0024
  Scenario: Generation can be requested for a selected subset
    Given several captured cues with complete recipes
    When the operator requests generation for two selected cues
    Then only those two are queued and the others stay pending

  @status:proposed @spec:A90 @spec:§8.10.7 @decision:0024
  Scenario: A capture without a valid recipe or enough intent stays pending
    Given a capture with no recipe and insufficient musical intent
    When generation is requested for all eligible pending cues
    Then that capture is reported as pending operator configuration and no arbitrary audio is generated

  @status:proposed @spec:A91 @spec:A92 @spec:§8.10.9 @decision:0024 @adr:0020
  Scenario: Capture and job admission are bounded
    Given configured limits for capture duration, captures per session, session storage, pending jobs and job duration
    When a request would exceed a limit or violate storage admission
    Then it is refused with a stable reason, existing material is unchanged and growth stays bounded

  @status:proposed @spec:A91 @spec:§8.10.8 @decision:0024 @decision:0025
  Scenario: A queued job does not start when it would interfere or is stale
    Given queued jobs and an active batch capture, or a stale target revision, or invalid sources, or CREATIVE was left
    When the scheduler considers the queue
    Then no heavyweight job starts and the reason is reported

  @status:proposed @spec:A91 @spec:§8.10.8 @decision:0024
  Scenario: A failed render preserves source material and unrelated candidates
    Given a source capture and two queued renders of which one fails
    When the failure is reported
    Then the source capture is retained and the successful candidate can be reviewed

  @status:proposed @spec:A91 @spec:§8.10.8 @decision:0024 @adr:0023
  Scenario: STOP is contextual and does not cancel pending jobs
    Given an active capture and several pending generation jobs
    When STOP is pressed
    Then only the capture is finalised and the pending jobs remain queued

  @status:proposed @spec:A91 @spec:§8.10.8 @decision:0024
  Scenario: Cancellation targets are distinct and retain source material
    Given an active capture, an active job, a pending job and an open session
    When each is cancelled in turn by explicit operator action
    Then each cancellation affects only its target and closing the session never silently deletes retained source material
    And nothing starts playing

  @status:proposed @spec:A92 @spec:§8.10.9 @decision:0024 @adr:0020
  Scenario: Committed captures are recovered after an interruption
    Given committed captures and a capture in progress when power is lost
    When the appliance restarts
    Then it is silent in PERFORMANCE, the committed captures and session state are preserved and the unfinished capture is not exposed as valid

  @status:proposed @spec:A92 @spec:§8.10.9 @decision:0024
  Scenario: The operator explicitly continues the session after a reboot
    Given a recovered session
    When the operator enters CREATIVE and chooses to continue it
    Then the session resumes from its saved state and neither recording nor generation resumed automatically

  @status:planned @spec:A92 @spec:§8.10.9 @adr:0031
  Scenario: Backups treat session material correctly
    Given retained session material
    When a full project backup and a performance backup are made and restored
    Then the full backup restores the editable session material and the performance backup restores a playable show without it

  @status:planned @spec:A93 @spec:§8.10.10 @adr:0023
  Scenario: A display or transport failure never starts a capture or advances a slot
    Given an armed slot and a management device that disconnects
    When the link is lost and restored
    Then no capture started, no slot advanced and no audio played

  @status:hardware @spec:A93 @spec:§8.10.10 @adr:0023
  Scenario: The management device is unplugged during a capture on the rig
    Given a capture in progress on the OptiPlex with the physical pedal
    When the management device cable is pulled
    Then the capture stays bounded and STOP on the physical controller finalises it safely

  @status:proposed @spec:A89 @spec:A91 @spec:§8.7.8 @decision:0024
  Scenario: Locked layers survive session refinement
    Given a locked layer in a cue of a session
    When the operator refines intent, adds takes and regenerates other layers
    Then the locked layer keeps its bytes and only explicitly selected layers change

  @status:proposed @spec:A94 @spec:§8.10.11 @decision:0024
  Scenario: Completing a session does not publish or activate a performance
    Given a completed session with approved arrangements
    When the session is closed
    Then nothing is published or activated and the operator explicitly chooses which arrangements become cues

  @status:proposed @spec:A94 @spec:§8.10.11 @decision:0024
  Scenario: Final cue order is independent of capture order
    Given cues captured in the order Interlude, Intro, Outro
    When the operator places them in the song's cue sequence
    Then the performance order follows the explicit placement and not the capture order

  @status:proposed @spec:A94 @spec:§8.10.11 @decision:0025
  Scenario: PERFORMANCE operates without session or generation dependencies
    Given an activated published build and no session data, worker, engine or model present
    When GO is pressed in PERFORMANCE
    Then the approved bytes play and nothing depends on the session or on generation

  @status:proposed @spec:A94 @spec:§8.10.2 @decision:0024
  Scenario: Sessions work with no AI, engine or instrument library
    Given none of an AI model, a synthesiser engine or an instrument library is installed
    When a planned or exploratory session captures passages and the operator reviews them
    Then capture, storage and review work and generation is reported unavailable without affecting them

  @status:hardware @spec:A95 @spec:§10.4
  Scenario: The management device offers session preparation, capture view and review
    Given the ASUS ZenPad P01Z (API 21, x86) connected in CREATIVE
    When the operator prepares a session, captures several passages without touching the screen and reviews them
    Then the capture view shows the listed items prominently and normal progression needs no touch interaction

  @status:hardware @spec:A30 @spec:§8.10.11
  Scenario: A multi-cue rehearsal session with the band becomes a published performance
    Given the complete rehearsal rig
    When the band captures several passages, generates and reviews cues, approves and publishes them and returns to PERFORMANCE
    Then the resulting cues play deterministically from approved bytes in their explicit order

  # ---- Owner decision OD-01 (2026-12-25): provisional song drafts in CREATIVE (ADR 0034, Accepted)

  @status:proposed @spec:A100 @spec:§8.10.13 @adr:0034 @decision:0024
  Scenario: A musician creates and names a provisional song draft entirely in CREATIVE
    Given CREATIVE mode with no song selected
    When the operator creates a provisional song draft, captures a riff and later names the draft
    Then no switch to MANAGEMENT was needed and the draft keeps its stable identity across the rename

  @status:proposed @spec:A100 @spec:§8.10.13 @adr:0034 @decision:0024
  Scenario: A provisional song draft persists across sessions and restarts and stays editable
    Given a draft with captures, takes and a draft cue
    When the appliance restarts and the operator enters CREATIVE
    Then the draft is listed, reviewable and editable without having been published

  @status:proposed @spec:A100 @spec:§8.10.13 @adr:0034 @adr:0017 @decision:0024
  Scenario: A draft is outside the published library, setlists and builds
    Given a provisional song draft with an approved creative arrangement
    When the published library, the setlists and the active build are inspected in PERFORMANCE
    Then the draft appears in none of them and nothing playable changed

  @status:proposed @spec:A100 @spec:§8.10.13 @adr:0034 @decision:0024
  Scenario: Creating, naming, approving or completing a draft publishes and activates nothing
    Given a provisional song draft
    When the operator creates, renames, approves its arrangement and completes its session
    Then no song revision is published and no build is activated

  @status:proposed @spec:A100 @spec:§8.10.13 @adr:0034 @decision:0024
  Scenario: A draft created in CREATIVE is published through the explicit MANAGEMENT workflow
    Given an approved provisional song draft created entirely in CREATIVE
    When the operator enters MANAGEMENT with the appliance idle and publishes a song revision, then manages the setlist and activates a build explicitly
    Then the revision is immutable and publication, setlist management and activation were each a separate explicit operation

  @status:proposed @spec:A100 @spec:§8.10.13 @adr:0034 @decision:0024
  Scenario: Publication and setlist management are refused outside MANAGEMENT
    Given CREATIVE mode and a draft
    When the operator requests publication of a song revision or a setlist change
    Then it is refused with a stable reason code and nothing changed

  @status:proposed @spec:A100 @spec:§8.10.13 @adr:0034 @decision:0024
  Scenario: A draft may be created and named in MANAGEMENT as well
    Given MANAGEMENT mode with the appliance idle
    When the operator creates and names a provisional song draft
    Then the draft exists as authoring state and nothing is published or activated

  # ---- Owner decision OD-03 (2026-12-25): foreground STOP semantics (F06)

  @status:proposed @spec:A102 @spec:§8.10.8 @decision:0024 @decision:0025
  Scenario: STOP during a capture while background work exists
    Given an active capture, one background generation job and two pending jobs
    When STOP is pressed
    Then only the capture is finalised and the background job and both pending jobs are unchanged

  @status:proposed @spec:A102 @spec:§8.10.8 @decision:0024
  Scenario: STOP during an audition while background work exists
    Given an active audition and a background generation job
    When STOP is pressed
    Then only the audition stops and the background job continues

  @status:proposed @spec:A102 @spec:§8.10.8 @decision:0024
  Scenario: STOP during an explicitly selected foreground generation
    Given an offline generation the operator explicitly selected as the foreground operation
    When STOP is pressed
    Then bounded cancellation is requested, a consistent draft is preserved and the source capture is retained

  @status:proposed @spec:A102 @spec:§8.10.8 @decision:0025
  Scenario: STOP while only background generation exists has no effect
    Given a background generation job and no foreground operation
    When STOP is pressed
    Then nothing is cancelled, nothing plays and the job continues

  @status:proposed @spec:A102 @spec:§8.10.8 @decision:0024
  Scenario: STOP while only pending jobs exist has no effect
    Given pending generation jobs and no foreground operation
    When STOP is pressed
    Then the queue is unchanged

  @status:proposed @spec:A102 @spec:§8.10.8 @decision:0024
  Scenario: A background render is never inferred to be the foreground operation
    Given a render under the immediate rendering policy that is consuming CPU and producing audio data
    When the foreground status is inspected
    Then the render is shown as background and is not the STOP target

  @status:proposed @spec:A102 @spec:§8.10.8 @decision:0024
  Scenario: The controller distinguishes foreground, background, pending and cancelling
    Given a foreground capture, a background job, pending jobs and a job being cancelled
    When the controller state is shown
    Then the four states are visibly distinct and the STOP target is identified

  @status:proposed @spec:A102 @spec:§8.10.8 @decision:0024 @adr:0023
  Scenario: Explicit cancellation of one background job
    Given a background generation job and a retained source capture
    When the operator cancels that job on the management device
    Then the job ends without a valid partial asset, the source and unrelated candidates are preserved, nothing plays and nothing is approved

  @status:proposed @spec:A102 @spec:§8.10.8 @decision:0024 @adr:0023
  Scenario: Explicit cancellation of one or several pending jobs
    Given several pending generation jobs
    When the operator cancels one selected job and then a deliberately selected set
    Then only those jobs leave the queue and the others stay queued

  @status:planned @spec:A102 @spec:§8.10.8 @adr:0023
  Scenario: Job cancellation needs no pedal gesture
    Given the foot controller with only GO and STOP
    When the available pedal actions are examined
    Then no long press, combination or new control is needed to cancel a background or pending job

  @status:planned @spec:A102 @spec:A93 @spec:§8.10.10 @adr:0023
  Scenario: The controller disconnects during a capture
    Given an active capture and background work
    When the management device disconnects
    Then the capture stays bounded, STOP on the physical controller finalises it and the background work is unaffected

  @status:proposed @spec:A102 @spec:§8.10.8 @decision:0024
  Scenario: The pending queue survives unrelated foreground STOP operations
    Given pending jobs and a sequence of captures and auditions each ended by STOP
    When the sequence completes
    Then the pending queue is exactly as before

  @status:planned @spec:A102 @spec:§6.2 @adr:0018
  Scenario: PERFORMANCE termination behaviour is unchanged
    Given a PERFORMANCE cue in any playing state and creative background work absent by construction
    When STOP is pressed
    Then the authored termination policy of ADR 0018 applies unchanged

  @status:planned @spec:A92 @spec:§11.5.1 @adr:0020
  Scenario: Retained session material is never removed for disuse
    Given retained captures, takes and drafts that have not been used for a long time and a storage shortage
    When the appliance cleans up automatically
    Then only explicitly disposable candidates and abandoned working material are removed, retained material stays, new work is refused if space is insufficient and the operator is told how to reclaim space
    # V4.2: the durable store protects reserved retention roots (capture, take, arrangement, layer_stem) and never collects
    # what any root names (tests.test_store_library.DurableLibraryTests.test_reserved_future_retention_roots_are_protected_without_any_behaviour).
    # The creative entities themselves arrive with V7; this scenario stays planned.

  # ---- Isolation of the performance timing path (ADR 0038, 0025, Proposed). Planned, none implemented ----------

  @status:planned @spec:A120 @adr:0038 @adr:0025
  Scenario: Creative, AI and generation workers cannot enter the performance timing path
    Given a creative job, an AI interpreter and a synthesis worker are present, stalled or crashed
    When a timing-sensitive cue plays in PERFORMANCE or REHEARSAL
    Then the clock, the observation and the adaptation use none of them and are unaffected by their failure

  @status:planned @spec:A120 @adr:0038 @adr:0039
  Scenario: PERFORMANCE has no inference, no persistent learning and no unapproved arrangement change
    Given every creative component is removed
    When the approved show is played
    Then it behaves identically, learns nothing, infers nothing and changes no arrangement, gain or timing behaviour
