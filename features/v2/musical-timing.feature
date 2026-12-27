# Cue V2 behavioural scenarios: adaptive musical timing, the shared musical clock, rehearsal learning and timing profiles
# Owner direction of 2026-12-27 (specification refinement): spec §4.2, §7.5, §8.12, §11.6; ADR 0038 to 0041 (all Proposed).
# NOT executed by a BDD framework. Status tags follow docs/specs/README.md (exactly one per scenario):
#   @status:planned  agreed behaviour awaiting implementation. EVERY runtime scenario in this file is planned and none is implemented; there are no @test tags.
#                    They are planned against ADRs that are still PROPOSED (the precedent of ADR 0019 and ADR 0025): the owner has not accepted them,
#                    and implementation starts only from an Accepted contract ADR (AGENTS.md).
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
  Scenario: Six different things are reported separately
    Given a running musical clock
    When its state is inspected
    Then the sample clock, elapsed time, estimated tempo, estimated beat phase, the musical position relative to an authored anchor and the confidence and validity of the evidence are distinct values
    And a tempo estimate never implies a beat phase and neither implies a musical position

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
    Given an approved timing profile with an opening estimate and no reliable live evidence yet
    When the operator presses GO as the band starts
    Then the cue starts without a lengthy acquisition period and the state is "using approved prior"
    And the estimate is refined smoothly and within bounds as evidence arrives

  @status:planned @spec:A110 @adr:0038
  Scenario: A cue that starts before the band uses its approved opening strategy
    Given a cue with free-running atmospheric layers and a beat-synchronised layer and an approved opening strategy that waits for evidence
    When the operator presses GO before the band is playing
    Then the free-running layers start immediately
    And the beat-synchronised layer waits or follows its authored tolerant opening until evidence or the approved prior permits

  @status:planned @spec:A110 @adr:0038
  Scenario: Early tempo acquisition never invents a tempo
    Given a timing-sensitive cue and a reference that has produced too little evidence
    When the clock is acquiring
    Then it reports "acquiring" and no tempo value
    And no hard-coded or default BPM is ever used

  @status:planned @spec:A110 @adr:0038
  Scenario: A first note is never aligned retrospectively
    Given a cue whose first timing-sensitive event is due before any evidence exists
    When GO is pressed
    Then the event follows the authored opening contract and is not retimed after the fact

  @status:planned @spec:A110 @adr:0038
  Scenario: Refusal when the required timing prerequisites are absent
    Given a cue whose opening is timing-sensitive, no reliable live evidence, no approved prior and no authored fallback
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
  Scenario: Half-time and double-time ambiguity is reported and resolved only by evidence or the approved prior
    Given a simulated reference that supports both a tempo and its half or double
    When the clock evaluates it
    Then the ambiguity is reported and the estimate follows the approved prior or stays low-confidence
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

  @status:planned @spec:A112 @adr:0038 @adr:0041
  Scenario: No unapproved fallback is ever used
    Given an arrangement whose timing-sensitive layer has an approved fallback
    When timing evidence is lost
    Then the layer does not keep playing at a fixed wrong tempo, is not silently muted if essential, is not substituted, does not change timing class and triggers no other cue
    And the song position is not advanced

  @status:planned @spec:A112 @adr:0041 @adr:0018
  Scenario: An essential timing loss with no authored strategy stops the cue safely like a required-layer failure
    Given a cue whose essential beat-synchronised layer has no strategy covering the loss
    When the reference is lost
    Then the cue stops with its authored bounded release and a visible fault
    And it is not counted as completion, the same cue is re-armed and nothing advances

  @status:planned @spec:A112 @adr:0038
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

  @status:planned @spec:A112 @adr:0038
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

  @status:planned @spec:A119 @adr:0038
  Scenario: A resource shortfall never turns into an unapproved musical fallback
    Given adaptive observation is suspended to protect playback
    When the timing-sensitive layer loses its estimate
    Then only the authored fallback applies, or readiness refuses before GO
    And no other behaviour is chosen to save a resource metric

  @status:planned @spec:A119 @adr:0038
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
