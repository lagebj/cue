# Cue V2 behavioural scenarios: adaptive musical timing, the shared musical clock, rehearsal learning and timing profiles
# Owner direction of 2026-12-27 (specification refinement): spec §4.2, §7.5, §8.12, §11.6; ADR 0038 to 0041 (all Accepted).
# NOT executed by a BDD framework. Status tags follow docs/specs/README.md (exactly one per scenario):
#   @status:planned  agreed behaviour awaiting implementation. Scenarios whose software portion V5T implemented carry @status:implemented and resolving @test tags (SIMULATED evidence only);
#                    the rest of this file stays planned.
#                    ADR 0038 to 0041 are ACCEPTED (owner, 2026-12-27) as contracts: an accepted contract is not an implementation, a qualification or a stage authorisation.
#                    A scenario becomes @status:implemented only with a resolving @test of an implementing sub-wave (ROADMAP V2T, V4T, V5T, V6T*, V7T).
#   @status:hardware physical qualification procedure (docs/V2-QUALIFICATION.md); satisfied only by a dated acceptance record, never by a test
# @requires-hardware marks a software scenario whose physical behaviour is still unqualified.
# Software scenarios use a SIMULATED rhythmic reference and deterministic timing traces. They are not evidence of concert readiness.
# No numerical limit appears here: tempo ranges, correction rates, phase bounds, hold times, latencies and layer counts are qualified bounds (spec §7.5.9).

Feature: Following the band without a click: musical clock, timing states, rehearsal learning and timing profiles

  # ---- Free-running material and the absence of a reference -------------------------------------------------

  @status:planned @spec:A111 @adr:0041
  Scenario: Free-running cues play without any rhythmic reference input
    Given an approved cue whose layers are all FREE_RUNNING and an appliance with no rhythmic reference input
    When the operator presses GO
    Then the cue plays exactly as an approved cue plays today on the deterministic sample timeline
    And no timing state other than "not required" is reported and no reference is requested

  @status:planned @spec:A111 @adr:0041
  Scenario: A cue without a timing profile remains usable
    Given a song that has no timing profile and a cue with only free-running layers
    When the song is armed in PERFORMANCE
    Then the cue is ready and plays, and the absence of a profile is shown as information, not as a fault

  # ---- The shared musical clock -----------------------------------------------------------------------------

  @status:planned @spec:A108 @adr:0038
  Scenario: The sample clock stays the foundation and the musical clock is an additional bounded interpretation
    Given a cue with a timing-sensitive layer and a simulated timing trace
    When the musical clock follows the trace
    Then every engine start, stop, loop boundary and fade is still scheduled in sample frames
    And the musical clock never replaces the sample-frame schedule

  @status:planned @spec:A108 @adr:0038
  Scenario: Nine different things are reported separately
    Given a running musical clock
    When its state is inspected
    Then the audio sample clock, monotonic elapsed time, estimated tempo, observed pulse, estimated beat phase, the authored musical anchor, the provisional GO-derived anchor, timing confidence (separately for tempo and for phase) and evidence freshness are distinct values
    And a tempo estimate never implies a beat phase, a learned tempo profile never establishes the current beat phase, and no single BPM value or single confidence indicator stands for them

  @status:planned @spec:A108 @adr:0038
  Scenario: All timing-sensitive layers of a cue follow one musical clock
    Given a cue with three timing-sensitive layers on both buses
    When the cue plays against a simulated trace
    Then one clock instance serves all three layers
    And no layer has its own estimator

  @status:planned @spec:A108 @adr:0038
  Scenario: The clock assumes neither constant tempo, four-four time nor that every transient is a beat
    Given simulated references with a changing tempo, an odd metre, ghost notes and fills
    When the clock tracks them
    Then no constant tempo, metre, beat per transient or subdivision is assumed
    And the loudest instrument is not treated as the clock

  @status:planned @spec:A108 @adr:0038
  Scenario: Steady tempo estimation and precise beat alignment are reported as different claims
    Given a simulated reference with a clear steady tempo but unreliable beat positions
    When the clock reports its state
    Then a tempo estimate may be available while beat phase is reported as not reliable
    And no false precision is presented

  @status:planned @spec:A108 @adr:0038
  Scenario: The live output is a deterministic function of the approved bytes, the approved profile and the timing trace
    Given the same approved assets, the same approved timing profile revision, the same parameters and the same recorded timing trace
    When the cue is rendered twice in the simulated engine
    Then the two outputs are identical
    And the approved asset bytes are unchanged by either run

  # ---- Early estimation and the opening situations ----------------------------------------------------------

  @status:planned @spec:A110 @adr:0038
  Scenario: A timing-sensitive cue follows sufficient rhythmic evidence when the band is already playing
    Given the band is already playing on a simulated reference with a sufficiently confident estimate before GO
    When the operator presses GO on a timing-sensitive cue
    Then the cue begins according to its authored timing and anchor contract using that estimate
    And the timing state is tracking

  @status:planned @spec:A110 @adr:0038 @adr:0040
  Scenario: A cue that starts with the band begins from an approved learned opening prior
    Given an approved timing profile pinned to the selected published revision with an opening tempo estimate, and no reliable live evidence yet
    When the operator presses GO as the band starts
    Then the pulse-following layers start without a lengthy acquisition period from that prior and the state is "using timing prior"
    And the prior supplies a tempo only and no beat phase, and the estimate is refined smoothly and within bounds as evidence arrives

  @status:planned @spec:A110 @adr:0038
  Scenario: A cue that starts before the band uses its approved opening strategy
    Given a cue with free-running atmospheric layers and a beat-synchronised layer and an approved opening strategy that waits for evidence
    When the operator presses GO before the band is playing
    Then the free-running layers start immediately
    And the beat-synchronised layer waits or follows its authored tolerant opening until an eligible tempo source and measured phase, or an authored provisional anchor strategy, permit it; a tempo prior alone never starts it

  @status:implemented @spec:A110 @adr:0038 @test:tests.test_timing_layers.OpeningSituationTests.test_C_without_evidence_the_wait_ends_in_the_authored_fallback_never_an_invented_tempo @test:tests.test_timing_layers.TempoAndPhaseAreDifferentClaimsTests.test_a_go_anchor_alone_never_starts_a_beat_layer_and_creates_no_tempo
  Scenario: Early tempo acquisition never invents a tempo
    Given a timing-sensitive cue and a reference that has produced too little evidence
    When the clock is acquiring
    Then it reports "acquiring" and no tempo value
    And no hard-coded or default BPM is ever used

  @status:implemented @spec:A110 @adr:0038 @test:tests.test_timing_layers.LateEventTests.test_no_event_is_ever_placed_before_the_frame_at_which_it_was_decided @test:tests.test_timing_layers.LateEventTests.test_a_late_phase_enters_only_at_the_next_future_entry_never_retroactively
  Scenario: A first note is never aligned retrospectively
    Given a cue whose first timing-sensitive event is due before any evidence exists
    When GO is pressed
    Then the event follows the authored opening contract and is not retimed after the fact

  @status:planned @spec:A110 @adr:0038
  Scenario: Refusal when the required timing prerequisites are absent
    Given a cue whose opening is timing-sensitive, no reliable live evidence, no eligible timing prior (no eligible tempo source) and no authored fallback
    When the operator presses GO
    Then the cue is refused as not ready with a stable reason and nothing plays
    And the cue stays armed and nothing advances

  @status:planned @spec:A110 @adr:0038
  Scenario: Readiness reports a missing reference capability before GO
    Given a cue that requires a qualified rhythmic reference and an appliance without one
    When the cue is armed
    Then readiness is not ready with the missing capability named
    And no different behaviour is substituted

  # ---- Tracking, ambiguity and sparse input -----------------------------------------------------------------

  @status:planned @spec:A108 @adr:0038
  Scenario: The cue adapts gradually as the band's tempo changes
    Given a tracking clock and a simulated reference whose tempo drifts steadily
    When the estimate changes
    Then adaptation follows smoothly within the qualified rate bound
    And tempo is never snapped when the estimator changes its opinion

  @status:planned @spec:A108 @adr:0038
  Scenario: Beat phase is estimated and corrected in small bounded steps
    Given a beat-synchronised layer and a simulated reference with a phase offset
    When the clock corrects phase
    Then each correction stays within the qualified phase bound and no audible jump is produced

  @status:planned @spec:A108 @adr:0038
  Scenario: Half-time and double-time ambiguity is reported and resolved only by evidence or an eligible timing prior
    Given a simulated reference that supports both a tempo and its half or double
    When the clock evaluates it
    Then the ambiguity is reported and the estimate follows the eligible timing prior or stays low-confidence
    And the cue never silently switches to the other reading

  @status:planned @spec:A108 @adr:0038
  Scenario: Sparse, irregular and inconsistent rhythmic signals reduce confidence rather than invent a pulse
    Given a simulated reference with few events, fills, long pauses and inconsistent spacing
    When the clock evaluates it
    Then confidence is lowered and the state becomes low confidence
    And the last estimate is held only for the qualified bound before the authored fallback begins

  @status:planned @spec:A108 @adr:0038
  Scenario: Slow tempos and silences are handled without false beats
    Given a very slow simulated reference and a pause inside a song
    When the clock evaluates it
    Then no beat is invented in the silence and the state reflects the loss of evidence

  # ---- Loss, fallback and recovery --------------------------------------------------------------------------

  @status:planned @spec:A112 @adr:0038 @adr:0041
  Scenario: Reference loss during an active cue starts only the approved degradation strategy
    Given a playing cue with a pulse-following layer whose approved strategy is to fade the layer
    When the reference is lost
    Then the state becomes "reference lost" then "fallback active" and only the authored fade runs
    And STOP, the other layers and the cue's completion semantics are unaffected

  @status:implemented @spec:A112 @adr:0038 @adr:0041 @test:tests.test_timing_degradation.TableTests.test_every_situation_class_importance_and_fallback_combination_resolves_exactly_as_the_specification_says @test:tests.test_timing_degradation.TableTests.test_the_plan_validator_refuses_what_would_leave_a_situation_unanswered_or_a_beat_return
  Scenario: No unapproved fallback is ever used
    Given an arrangement whose timing-sensitive layer has an approved fallback
    When timing evidence is lost
    Then the layer does not keep playing at a fixed wrong tempo, is not silently muted if essential, is not substituted, does not change timing class and triggers no other cue
    And the song position is not advanced

  @status:implemented @spec:A112 @adr:0041 @adr:0018 @test:tests.test_timing_degradation.ImportanceAndAuthoredStrategyTests.test_an_essential_loss_with_no_authored_strategy_stops_the_cue_safely_it_is_never_a_completion @test:tests.test_timing_degradation.ImportanceAndAuthoredStrategyTests.test_the_failure_uses_the_authored_bounded_release_not_an_abrupt_mute
  Scenario: An essential timing loss with no authored strategy stops the cue safely like a required-layer failure
    Given a cue whose essential beat-synchronised layer has no strategy covering the loss
    When the reference is lost
    Then the cue stops with its authored bounded release and a visible fault
    And it is not counted as completion, the same cue is re-armed and nothing advances

  @status:implemented @spec:A112 @adr:0038 @test:tests.test_timing_degradation.FailureTableScenarioTests.test_reference_loss_then_reacquisition_pulse_returns_gradually_where_authored_beat_does_not_restart
  Scenario: Recovery after reference loss is gradual, bounded and never starts audio
    Given a cue in fallback after a lost reference whose authored contract allows return
    When confidence recovers
    Then the state passes through "recovering" and adaptation resumes gradually
    And no omitted cue is triggered, no new audio starts and no song position changes

  @status:planned @spec:A112 @adr:0038
  Scenario: Clipping, false onsets and insufficient level degrade confidence and are reported
    Given a simulated reference with clipping, false onsets and a very low level
    When the clock evaluates each
    Then each is reported as clipping, unreliable or insufficient and never as a good estimate

  @status:implemented @spec:A112 @adr:0038 @test:tests.test_timing_degradation.TimingNeverDrivesLifecycleTests.test_timing_state_changes_never_change_the_engine_the_generation_or_the_armed_cue @test:tests.test_timing_workload_context.ContextTests.test_a_timing_state_change_never_changes_the_control_epoch_or_the_mode
  Scenario: Timing state changes never change the mode or the control epoch
    Given any timing state transition
    When it occurs
    Then the mode, the control epoch and the armed cue are unchanged

  # ---- The rhythmic reference input -------------------------------------------------------------------------

  @status:planned @requires-hardware @spec:A109 @adr:0038
  Scenario: The rhythmic reference input is explicit, selected by the operator and replaceable
    Given two simulated interface profiles with different input channels
    When the operator selects the reference channel on each
    Then the selection is explicit, persists as configuration only through the staged idle contract and changes no cue behaviour

  @status:planned @requires-hardware @spec:A109 @adr:0038
  Scenario: Cue's own audio return is excluded and the input is never passed through
    Given a configured reference input and a playing cue
    When routing is validated
    Then the reference cannot contain Cue's own return, no direct monitoring or pass-through exists and a route that would create feedback is refused

  @status:planned @requires-hardware @spec:A109 @adr:0038
  Scenario: Signal presence is distinct from reliable musical timing
    Given a simulated input with a clear signal but no usable rhythm
    When the input is inspected
    Then it is reported as present and as insufficient confidence for timing
    And absence, clipping and insufficient level are reported as separate conditions

  # ---- Workload protection ----------------------------------------------------------------------------------

  @status:planned @spec:A119 @adr:0038 @adr:0025
  Scenario: Resource overload does not compromise STOP or existing playback
    Given a playing cue with adaptive and free-running layers and a simulated estimator that exceeds its budget
    When the load is injected and STOP is pressed
    Then STOP responds within its target and free-running playback continues uninterrupted
    And observation is degraded or suspended

  @status:implemented @spec:A119 @adr:0038 @test:tests.test_timing_degradation.FailureTableScenarioTests.test_resource_exhaustion_degrades_observation_first_and_never_to_an_unapproved_fallback @test:tests.test_timing_degradation.TableTests.test_an_optional_layer_can_never_reach_an_unapproved_muting
  Scenario: A resource shortfall never turns into an unapproved musical fallback
    Given adaptive observation is suspended to protect playback
    When the timing-sensitive layer loses its estimate
    Then only the authored fallback applies, or readiness refuses before GO
    And no other behaviour is chosen to save a resource metric

  @status:implemented @spec:A119 @adr:0038 @test:tests.test_timing_workload_context.WorkloadClassTests.test_only_listed_combinations_are_admitted_and_the_rest_are_refused @test:tests.test_timing_workload_context.WorkloadClassTests.test_an_unsupported_combination_refuses_go_and_nothing_starts
  Scenario: A combination that is not listed as supported is not ready
    Given a cue whose adaptive layer count exceeds the qualified supported combination for the device profile
    When the cue is armed
    Then it is not ready with a stable reason and nothing plays

  # ---- REHEARSAL learning and timing profiles ---------------------------------------------------------------

  @status:planned @spec:A113 @adr:0040 @adr:0039
  Scenario: Repeated rehearsals improve a candidate timing profile
    Given a song rehearsed several times with reliable simulated references
    When the evidence is committed while idle after each run
    Then the candidate profile's confidence and observation count grow and its tempo range narrows
    And no approved profile changes

  @status:planned @spec:A113 @adr:0040
  Scenario: Unreliable or anomalous observations cannot replace established knowledge
    Given a candidate with well-established evidence and a new run with clipping, loss and a wildly different tempo
    When the evidence is committed
    Then the run is rejected or heavily down-weighted and the established knowledge stands
    And contradictory evidence lowers confidence conservatively instead of overwriting

  @status:planned @spec:A113 @adr:0040 @adr:0039
  Scenario: Evidence is volatile during a run and committed only while idle
    Given a rehearsal run that is playing
    When evidence accumulates and then power is lost before the run ends
    Then no partial profile exists and nothing was written during playback

  @status:planned @spec:A113 @adr:0040
  Scenario: The band is never recorded continuously for timing and retained evidence is compact and bounded
    Given a long rehearsal
    When evidence is retained
    Then no continuous recording exists, compact evidence is kept instead of raw audio by default and the retained amount stays within its bound

  @status:planned @spec:A113 @adr:0039 @adr:0040
  Scenario: PERFORMANCE does not persist learning
    Given a performance with a timing-sensitive cue and a reliable reference
    When the show is played
    Then live timing state is discarded at the end of the run and nothing about timing is written

  @status:planned @spec:A113 @adr:0040
  Scenario: No automatic change to an approved profile or a published performance
    Given an approved timing profile referenced by a published performance revision
    When any number of rehearsals add evidence
    Then the approved profile revision and the published revision are unchanged
    And only a candidate may differ

  @status:planned @spec:A113 @adr:0040
  Scenario: Explicit profile approval and rollback
    Given a candidate and an approved revision
    When the operator trials the candidate in a rehearsal run, then approves it, then returns to the earlier revision
    Then a trial changes nothing persistent, approval creates a new immutable revision, and rollback selects the earlier retained revision without deleting the later one

  @status:planned @spec:A113 @adr:0040
  Scenario: An approved profile reaches a performance through a new revision without copying or regenerating audio
    Given an approved arrangement and a newly approved profile revision
    When the operator publishes a performance revision referencing it
    Then the asset digests of the stems are unchanged and no byte is copied or regenerated
    And the earlier performance revision still references its earlier profile revision

  @status:planned @spec:A113 @adr:0040
  Scenario: Learned timing is reset only by an explicit, confirmed maintenance action
    Given learned timing for a song that is referenced by a published revision
    When the operator resets it in MANAGEMENT
    Then the confirmation names what stays referenced and the approved revisions in use are preserved

  @status:planned @spec:A113 @adr:0040
  Scenario: The operator can see whether a song has enough timing evidence
    Given a song with sparse evidence and a song with sufficient evidence
    When the rehearsal view is inspected
    Then each is reported as insufficient or sufficient in plain words without raw metrics

  @status:planned @spec:A114 @adr:0039 @adr:0040
  Scenario: Rehearsal repetition and navigation restart timing context without altering profiles
    Given a rehearsal of a song that is repeated, then navigated back with PREVIOUS and RESET
    When each restart occurs
    Then timing context starts again from the approved prior and fresh evidence
    And navigation keeps its existing meaning and starts no audio

  # ---- Hardware qualification (never satisfied by a test) ---------------------------------------------------

  @status:hardware @spec:A122
  Scenario: The band plays without a click track and Cue follows within the qualified bounds
    Given the exact qualified configuration on the rig and PA, the qualified reference and an approved timing profile
    When the band rehearses and then performs a timing-sensitive song with tempo drift and a start before the band
    Then Cue follows, degrades only as authored, and the band judges the result acceptable
    And adaptive timing is not called supported before this record and the roadmap sub-waves are complete

  @status:hardware @spec:A123
  Scenario: The rhythmic reference routing is verified at the rehearsal rig and at FOH
    Given the separately routed analogue reference feed and the one-feed FOH requirement
    When levels, channel, latency, feedback safety and the exclusion of Cue's own return are verified by the operator and the sound engineer
    Then the recorded configuration is the qualified one and the main recording clock architecture is untouched

  @status:hardware @spec:A124
  Scenario: Worst-case resources, thermal behaviour and headroom with adaptive and free-running layers on the OptiPlex
    Given the OptiPlex with Bus A and Bus B playing, the display and controller connected and adaptive and free-running layers
    When a prolonged soak records CPU, single-core saturation, deadlines, xruns, temperature, RAM, swap, latency and combined peaks including adaptation extremes
    Then the supported combinations are those recorded and every other combination is not ready

  # ---- PR 29 remediation: rehearsal workflow, candidate evaluation, anchors and the clock relationship --------
  # Planned against Accepted ADR 0038, 0039, 0040, 0041. Owner decisions O1 to O8 are approved (2026-12-27); no ADR is accepted by this change.

  @status:planned @spec:A125 @adr:0039 @adr:0040
  Scenario: A first rehearsal of a song with no profile, no prior and no reliable beat phase can still learn
    Given a song with timing-sensitive generated material, no learned profile, no eligible timing prior and no reliable beat phase
    When the operator selects the song in REHEARSAL and explicitly starts an observation run and the band plays without a click
    Then the configured rhythmic reference is observed with bounded compact observations
    And timing-sensitive layers that cannot safely begin are withheld without ending the run
    And when the operator stops the run a candidate timing profile is produced or "not enough evidence" is reported, never an invented profile

  @status:planned @spec:A125 @adr:0039
  Scenario: A reference-only rehearsal run works while every generated layer is silent
    Given a rehearsal run for a song whose generated layers are all silent
    When the band plays and the operator stops the run
    Then timing observations were collected and evaluated and no generated audio was started
    And learning did not depend on any timing-sensitive playback succeeding

  @status:planned @spec:A125 @adr:0039
  Scenario: A rehearsal run starts and ends only by explicit operator action
    Given REHEARSAL is entered, a song is selected and audio is present at the reference input
    When nothing is explicitly started
    Then no run exists, nothing is observed for learning and nothing is recorded
    And a run needs no manual tempo, tap tempo or new pedal combination, and GO and STOP keep their meaning

  @status:planned @spec:A125 @adr:0039 @adr:0040
  Scenario: Cancelling a rehearsal run discards everything it gathered
    Given a running observation run that has gathered observations
    When the operator cancels the run
    Then its evidence is discarded, no candidate is created or changed, no approved profile changes and the previous state is intact
    And an interrupted run (an abort) likewise leaves no partial profile data

  @status:planned @spec:A125 @adr:0040
  Scenario: Observations are attributed to the right song and passage and retained compactly
    Given an observation run through a song with authored passage landmarks
    When the run is completed
    Then each observation is attributed to the selected song, cue and authored passage by the armed position and the operator's actions, never by autonomous section recognition
    And unattributable observations are discarded and only compact timing observations, never raw rehearsal audio, are retained within the bounds

  @status:planned @spec:A125 @spec:A113 @adr:0040
  Scenario: Repeated runs contribute conservatively to one candidate
    Given several completed runs of the same song, one of them anomalous
    When their evidence is combined
    Then the candidate is refined by the reliable runs and the anomalous run neither overwrites nor dominates

  @status:planned @spec:A113 @adr:0040 @adr:0039
  Scenario: An unapproved candidate can be selected for evaluation in a later rehearsal
    Given a candidate timing profile that has not been approved
    When the operator selects it for evaluation in REHEARSAL
    Then the run uses it as a volatile selection and the display says it is an unapproved candidate
    And it does not bypass the minimum timing confidence or the adaptive playback safety constraints

  @status:planned @spec:A113 @spec:A120 @adr:0040
  Scenario: An unapproved candidate never enters PERFORMANCE
    Given an unapproved candidate profile and the active performance revision
    When PERFORMANCE is entered, a cue is armed and GO is pressed
    Then only the approved profile pinned to the published revision may serve as a prior and the candidate is not selectable, usable as a prior, applied or promoted
    And approving the candidate later still creates a new immutable performance revision only through publication

  @status:planned @spec:A113 @adr:0040
  Scenario: The four timing objects are distinguished
    Given a transient estimate of the current run, an unapproved candidate, an approved profile revision and an approved profile pinned to a published revision
    When the rehearsal display and the inspection are read
    Then each is identified as exactly one of the four kinds and none is reported as another

  @status:planned @spec:A127 @adr:0038 @adr:0041
  Scenario: A free-running layer starts without any timing evidence while a beat-synchronised layer waits
    Given a cue with a free-running drone and a beat-synchronised piano motif and no timing evidence
    When the operator presses GO
    Then the drone starts and is not stretched or resynchronised
    And the piano motif follows its authored fallback or the cue is refused as not ready, and no tempo is invented

  @status:planned @spec:A110 @adr:0038 @adr:0041
  Scenario: A pulse-following layer starts from an approved prior and adapts gradually
    Given a cue with a pulse-following synthesiser texture and an eligible approved tempo prior for its song, pinned to the published revision
    When the operator presses GO before any live evidence exists
    Then the layer starts on the approved prior as its tempo source and adapts gradually as reliable observations arrive, never snapping

  @status:implemented @spec:A127 @adr:0038 @adr:0041 @test:tests.test_timing_layers.TempoAndPhaseAreDifferentClaimsTests.test_a_beat_layer_is_never_started_on_tempo_alone_live @test:tests.test_timing_layers.TempoAndPhaseAreDifferentClaimsTests.test_a_beat_layer_is_never_started_on_a_prior_alone
  Scenario: Beat-synchronised playback is refused when only tempo is known
    Given a beat-synchronised layer with no reliable measured beat phase and no authored provisional anchor strategy, but an eligible tempo source (a reliable live estimate or an eligible timing prior)
    When the operator presses GO
    Then the layer is not started on tempo alone and follows its authored fallback or is refused according to its importance

  @status:planned @spec:A127 @adr:0038 @adr:0041
  Scenario: A beat-synchronised layer may start from an explicitly authored provisional GO anchor
    Given a beat-synchronised layer whose approved arrangement authors a provisional GO anchor and its fallback, and an eligible tempo source
    When the operator presses GO
    Then the layer starts from the provisional anchor at the tempo of that source, shown as provisional, not as tracking
    And the anchor is treated as an operator-provided reference, not proof that the band is in phase

  @status:implemented @spec:A127 @adr:0038 @adr:0041 @test:tests.test_timing_layers.TempoAndPhaseAreDifferentClaimsTests.test_a_go_anchor_alone_never_starts_a_beat_layer_and_creates_no_tempo
  Scenario: A provisional GO anchor alone never starts a beat-synchronised layer
    Given a beat-synchronised layer that authors a provisional GO anchor but has no eligible tempo source
    When the operator presses GO
    Then the anchor establishes a provisional position and no tempo, so the layer follows its authored fallback or is refused according to its importance, and no tempo is invented

  @status:planned @spec:A113 @spec:A127 @adr:0038 @adr:0040 @adr:0039
  Scenario: A selected eligible candidate may serve as a temporary tempo prior in a later rehearsal
    Given a song whose first rehearsal produced an unapproved candidate belonging to that song, with known revision and provenance and sufficient confidence and freshness
    When the operator explicitly selects it for evaluation in REHEARSAL and a timing-sensitive cue opens
    Then a pulse-following layer may start from the candidate as a tempo prior, identified to the operator as candidate timing
    And the same qualified timing and safety constraints apply as for an approved prior and the candidate supplies no beat phase

  @status:planned @spec:A113 @adr:0038 @adr:0040
  Scenario: An insufficiently reliable candidate cannot bypass readiness
    Given a selected candidate that is not eligible (low confidence, stale, another song, unknown provenance or a disallowed opening strategy)
    When a timing-sensitive cue is armed and GO is pressed in REHEARSAL
    Then the candidate is not used as a prior, the cue is refused or follows its authored fallback, and no bound is lowered

  @status:planned @spec:A113 @spec:A127 @adr:0038 @adr:0040
  Scenario: Selecting a candidate does not establish beat phase
    Given a selected eligible candidate and a beat-synchronised layer with no measured phase and no authored provisional anchor strategy
    When the cue opens in REHEARSAL
    Then the beat-synchronised layer is not started on the candidate's tempo alone

  @status:planned @spec:A113 @adr:0039 @adr:0040
  Scenario: Ending the rehearsal evaluation clears the temporary candidate selection
    Given a candidate selected as a temporary prior for an evaluation run
    When the evaluation ends, REHEARSAL is left or the appliance restarts
    Then no candidate selection remains and the next opening uses only eligible approved priors or live evidence

  @status:planned @spec:A113 @adr:0040 @adr:0036
  Scenario: Explicit approval and publication are both required before a candidate influences PERFORMANCE
    Given a candidate that performed well as a temporary prior in REHEARSAL
    When it is not approved, or is approved but not published and activated
    Then PERFORMANCE does not use it, and only an explicit approval followed by publication of a new immutable revision and its activation lets it serve as the pinned approved prior

  @status:implemented @spec:A127 @adr:0038 @test:tests.test_timing_layers.ProvisionalAnchorLifecycleTests.test_measured_phase_replaces_the_anchor_by_bounded_smooth_correction @test:tests.test_timing_layers.ProvisionalAnchorLifecycleTests.test_the_correction_steps_are_each_bounded_and_the_phase_does_not_jump
  Scenario: Measured phase replaces a provisional anchor through bounded smooth correction
    Given a layer running on a provisional anchor
    When reliable observed beat phase arrives within the correctable range
    Then the layer converges smoothly to the measured phase with no abrupt phase jump, no catch-up playback and no retroactive triggering of missed events

  @status:implemented @spec:A127 @adr:0038 @adr:0041 @test:tests.test_timing_layers.ProvisionalAnchorLifecycleTests.test_substantial_disagreement_follows_the_authored_fallback_and_does_not_chase
  Scenario: Substantial disagreement between provisional and measured phase follows the authored fallback
    Given a layer on a provisional anchor and measured phase that disagrees beyond the qualified bound
    When the evidence is reliable
    Then the layer does not chase it and follows its authored fallback and other layers of the cue are decided on their own

  @status:implemented @spec:A127 @adr:0038 @adr:0041 @test:tests.test_timing_layers.ProvisionalAnchorLifecycleTests.test_the_anchor_expires_when_no_reliable_observation_arrives
  Scenario: A provisional anchor expires when reliable observations do not arrive
    Given a layer on a provisional anchor and no reliable observation for the qualified time
    When the time passes
    Then the anchor expires, the layer follows its authored fallback and the provisional anchor is never held indefinitely nor reported as measured

  @status:implemented @spec:A127 @adr:0038 @test:tests.test_timing_layers.LateEventTests.test_a_start_with_no_future_entry_follows_the_fallback_it_is_omitted_not_played_late @test:tests.test_timing_layers.LateEventTests.test_a_missed_authored_offset_is_omitted_for_an_optional_layer_and_fails_an_essential_one
  Scenario: Late acquisition of phase never plays missed events
    Given a beat-synchronised layer that was held and a phase that becomes reliable late
    When the layer re-enters
    Then it enters only at its next authored entry point that is still in the future and no past event is played and no other cue is started

  @status:planned @spec:A112 @adr:0038 @adr:0041
  Scenario Outline: A timing failure is resolved per layer from its class, fallback and importance
    Given a cue with free-running, pulse-following and beat-synchronised layers and the situation "<situation>"
    When the situation occurs
    Then each layer behaves as its authored fallback and importance prescribe, free-running layers continue, and no global fallback is applied

    Examples:
      | situation |
      | missing rhythmic input at song start |
      | reliable tempo but unreliable beat phase |
      | stale observations |
      | significant disagreement with the learned profile |
      | temporary rhythmic ambiguity |
      | input overload or clipping |
      | resource exhaustion |
      | loss and reacquisition of timing confidence |

  @status:planned @spec:A127 @adr:0038
  Scenario: Beat-synchronised operation is not claimed where the capture and playback clock relationship is unknown
    Given a configuration whose capture and playback devices have no qualified clock relationship
    When beat-synchronised layers are checked for readiness
    Then they are not ready and the configuration is not described as supporting beat-synchronised operation
    And pulse-following adaptation remains available only if independently qualified, and free-running cues are unaffected

  @status:planned @spec:A127 @adr:0038
  Scenario: Input observations are timestamped on the capture clock and mapped through declared latencies
    Given a qualified full-duplex interface profile with declared capture, processing and output latency
    When an observation is placed on the playback timeline
    Then it is timestamped on the capture stream's sample counter, compensated by the declared latencies, and a variable latency is reported as a finding

  @status:planned @spec:A119 @adr:0038
  Scenario: Failure of the timing subsystem never compromises USB playback or STOP
    Given USB setlist playback and a generated cue with adaptive layers are playing and the timing worker stops, hangs or crashes
    When STOP is pressed
    Then USB playback and STOP respond as before, the timing path degrades or stops as authored and no unapproved musical fallback occurs

  @status:planned @spec:A119 @adr:0038
  Scenario: The stage readiness levels are independent
    Given an appliance qualified at the V1 level and the free-running level but not at the adaptive level
    When readiness is reported
    Then the V1 and free-running levels stay supported and only the adaptive level is not claimed

  @status:planned @spec:A113 @spec:A126 @adr:0040 @adr:0036
  Scenario: Performance revision identity is unchanged by rehearsal, evaluation and approval
    Given an active and a previous performance revision and a rehearsal that produced and approved a new profile
    When the revisions are inspected before publishing
    Then both revisions keep their identity, digests and pinned profile, and only a new publication creates a new immutable revision referencing the new profile and the unchanged assets

  # ---- Owner decisions OD-V5T-1 to OD-V5T-7 (explicitly approved 2026-12-29, PR 42 review; spec 7.5.12a, V2-DECISIONS) -------------
  # An accepted requirement is not an implemented capability: each scenario is implemented only where a resolving @test exists; hardware is never claimed.

  @status:implemented @spec:A112 @adr:0041 @test:tests.test_timing_owner_decisions.OD1OptionalLayersNeedCompleteAuthoredFallbackTests.test_an_optional_layer_without_complete_coverage_is_refused_before_audio @test:tests.test_timing_owner_decisions.OD1OptionalLayersNeedCompleteAuthoredFallbackTests.test_a_complete_authored_omission_is_admitted_and_is_not_arbitrary_muting
  Scenario: An optional timing-sensitive layer needs complete authored fallback coverage (OD-V5T-1)
    Given an optional adaptive layer whose authored fallback is missing or does not cover every applicable situation
    When the cue is admitted
    Then it is refused before any sound, because optional never means arbitrary omission, muting or substitution

  @status:implemented @spec:A110 @adr:0041 @test:tests.test_timing_layers.LateEventTests.test_a_late_phase_enters_only_at_the_next_future_entry_never_retroactively @test:tests.test_timing_layers.LateEventTests.test_a_start_with_no_future_entry_follows_the_fallback_it_is_omitted_not_played_late
  Scenario: A missed musical event is never played retrospectively (OD-V5T-2)
    Given a timing-sensitive layer whose event time has already passed
    When the timing decision is made
    Then the event is not played late and not triggered at a later arbitrary position
    And the authorised fallback applies or, for an essential layer with none, the cue fails

  @status:implemented @spec:A112 @adr:0041 @test:tests.test_timing_owner_decisions.OD3AndOD2ReentryAndMissedEventsTests.test_unsupported_return_strategies_are_refused_not_ignored @test:tests.test_timing_layers.LateEventTests.test_a_late_phase_enters_only_at_the_next_future_entry_never_retroactively
  Scenario: Beat-synchronised re-entry only at authored future entry points (OD-V5T-3)
    Given a beat-synchronised layer
    When it may start or re-enter
    Then it does so only at an explicitly authored future entry point on sufficiently reliable timing evidence
    And an unsupported return strategy is refused at admission, and V5T adds no further re-entry capability

  @status:implemented @spec:A116 @adr:0041 @test:tests.test_timing_owner_decisions.OD4FixedDurationAdaptiveLoopsAreRefusedTests.test_a_loop_of_a_fixed_number_of_frames_is_refused_at_admission @test:tests.test_timing_owner_decisions.OD4FixedDurationAdaptiveLoopsAreRefusedTests.test_a_loop_whose_region_is_not_its_authored_musical_length_is_refused
  Scenario: Fixed-frame-duration adaptive loops are refused (OD-V5T-4)
    Given an adaptive layer whose loop is a fixed number of sample frames, or whose region is not its authored musical length
    When the cue is admitted
    Then it is refused before any sound until such loops are explicitly implemented and qualified

  @status:implemented @spec:A127 @adr:0041 @test:tests.test_timing_owner_decisions.OD5OneSharedAnchorPositionPerCueTests.test_layers_that_author_different_anchor_positions_are_refused @test:tests.test_timing_remediation.F03PerLayerAnchorAuthorisationTests.test_only_the_layer_that_authorised_the_anchor_starts_from_it_and_admission_agrees_with_execution @test:tests.test_timing_remediation2.F13PerLayerAnchorDisagreementTests.test_a_disagreement_below_the_global_limit_but_above_one_layers_limit_is_that_layers_fallback
  Scenario: One shared provisional anchor position per cue, authorised per layer (OD-V5T-5)
    Given a cue whose layers author provisional anchors
    Then every anchor names the same musical position
    And each layer keeps its own authorisation, expiry, disagreement tolerance and fallback, and no layer borrows another's anchor

  @status:implemented @spec:A108 @adr:0038 @test:tests.test_timing_layers.TempoAndPhaseAreDifferentClaimsTests.test_a_beat_layer_is_never_started_on_tempo_alone_live @test:tests.test_timing_remediation3.F14OverlappingConditionsNeverBypassARequirementTests.test_profile_disagreement_plus_historical_phase_falls_back_for_the_beat_layer_only
  Scenario: Tempo alone is insufficient for beat-synchronised execution (OD-V5T-6, consumer side)
    Given a beat-synchronised layer and a timing source that supplies tempo but no current, reliable musical position
    Then the layer neither starts nor continues to follow, and its authored fallback applies
    And this is a capability requirement on the future tracker; no estimator, library or algorithm is selected

  @status:planned @spec:A112 @adr:0018 @adr:0041
  Scenario: An optional layer's execution failure does not automatically end the cue (OD-V5T-7; implementation in the executor wave)
    Given an optional layer with an authorised degradation strategy, safely isolated, within admitted resource bounds, whose silence and termination acknowledgements are known
    When its executor fails
    Then unaffected layers continue
    But where isolation, resource bounds or the silence acknowledgement cannot be established the existing controlled cue failure and termination contract applies and no PR 41 guarantee is weakened

  # ---- PR 42 third review pass (F14 to F16): composition, beat-evidence freshness, approved profile identity (SIMULATED) ----------------

  @status:implemented @spec:A112 @adr:0041 @test:tests.test_timing_remediation3.F14OverlappingConditionsNeverBypassARequirementTests.test_profile_disagreement_plus_anchor_disagreement_is_the_layers_fallback @test:tests.test_timing_remediation3.F14OverlappingConditionsNeverBypassARequirementTests.test_a_layer_within_its_limit_keeps_following_live_when_live_disagrees_with_the_profile
  Scenario: Overlapping timing conditions never bypass a layer's requirement
    Given a beat-synchronised layer and live evidence that disagrees with the approved profile
    When the layer's phase is historical, unavailable or beyond its own anchor bound
    Then it does not follow, and its authored fallback applies
    But when its prerequisites hold, eligible live timing leads and the profile is never rewritten

  @status:implemented @spec:A127 @adr:0038 @test:tests.test_timing_remediation3.F15PhaseFreshnessIsMeasuredFromTheBeatTests.test_a_beat_that_is_old_on_arrival_is_not_phase_even_when_the_report_alone_is_acceptable @test:tests.test_timing_remediation3.F15PhaseFreshnessIsMeasuredFromTheBeatTests.test_repeated_beat_with_collapsed_phase_confidence_invalidates_phase_and_repeats_cannot_restore_it
  Scenario: Phase freshness is the age of the beat evidence, not of the report
    Given a report that names an old beat, or repeats a beat with collapsed phase confidence
    Then the phase is not current although the report's tempo may be, and repeats never restore it

  @status:implemented @spec:A110 @adr:0040 @adr:0041 @test:tests.test_timing_remediation3.F16ApprovedProfileIdentityTests.test_a_relabelled_approved_meaning_is_refused @test:tests.test_timing_remediation3.F16ApprovedProfileIdentityTests.test_the_wrong_cue_is_refused_whether_or_not_an_ordinal_is_supplied
  Scenario: An approved timing prior is bound to the actual song revision and cue
    Given an approved timing meaning verified for one song revision
    When a prior labelled for another song, or a cue-specific passage of another cue, or with no association information, is offered
    Then the prior is unavailable with a stable reason and the cue follows its authored opening
