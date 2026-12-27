# Cue V2 behavioural scenarios: musical context, harmonic interpretation and strategies
# NOT executed by a BDD framework. See docs/specs/README.md for the status tags. Every scenario here is @status:proposed (the governing ADR is Proposed) or @status:hardware;
# none is implemented, hardware-qualified or passing. Owner-directed refinement of 2026-12-25 (spec sections 8.5 to 8.7 and 10.4).

Feature: Musical context awareness and harmonic strategies

  @status:proposed @spec:A69 @spec:§8.7.1 @decision:0024
  Scenario: A single detected pitch does not establish a scale
    Given an analysis fixture containing one sustained C
    When the musical context is derived
    Then no major or other scale is assumed and the observation is reported as a pitch with its confidence

  @status:proposed @spec:A69 @spec:§8.7.1 @decision:0024
  Scenario: A power chord does not establish major or minor tonality
    Given an analysis fixture containing a C and G power chord
    When the musical context is derived
    Then neither major nor minor is established and the ambiguity is reported

  @status:proposed @spec:A69 @spec:§8.7.2 @decision:0024
  Scenario: Ambiguous tonal evidence is reported with uncertainty
    Given source observations with competing tonal centres
    When the harmonic interpretation is produced
    Then candidates carry their confidence and nothing inferred is presented as established fact

  @status:proposed @spec:A70 @spec:§8.7.1 @decision:0024
  Scenario: A chromatic pitch collection remains a valid generation source
    Given an observed chromatic pitch collection
    When a layer uses the observed pitch collection strategy
    Then generation proceeds from that collection and no note is corrected into a guessed scale

  @status:proposed @spec:A70 @spec:§8.7.4 @decision:0024
  Scenario: Explicit scale-constrained generation respects the selected pitch collection
    Given an operator-selected root and scale
    When a layer generates under the scale-constrained strategy
    Then every generated pitch belongs to the selected collection

  @status:proposed @spec:A70 @spec:§8.7.3 @decision:0024
  Scenario: An operator override takes precedence over an inferred context
    Given an inferred tonal centre and an explicit operator root
    When the context is resolved
    Then the operator's value applies and the inferred value remains visible as advice with its source and confidence

  @status:proposed @spec:A71 @spec:§8.7.3 @decision:0024
  Scenario: Different passages of one song may use different harmonic contexts
    Given an explicit song profile and an explicit cue or passage constraint with a different tonal centre
    When the contexts are resolved
    Then the passage uses its explicit constraint and the rest of the song keeps the profile
    And the song profile does not force one tonality on every passage

  @status:proposed @spec:A71 @spec:§8.7.4 @decision:0024
  Scenario: Different layers may use different harmonic strategies
    Given a drone layer using tonal anchoring and a piano layer using octave following
    When the arrangement is generated
    Then each layer follows only its own strategy within the applicable context

  @status:proposed @spec:A71 @spec:§8.7.4 @decision:0024
  Scenario: A non-tonal layer is independent of scale information
    Given a non-tonal texture layer in a song with a declared scale
    When the layer is generated
    Then the scale does not constrain it

  @status:proposed @spec:A71 @spec:§8.7.4 @decision:0024
  Scenario: Controlled dissonance requires an explicitly supported strategy
    Given a layer without the controlled dissonance strategy and uncertain source evidence
    When it is generated
    Then no dissonance is introduced as a side effect of uncertainty
    And with the strategy and explicit bounds selected, dissonance stays within those bounds

  @status:proposed @spec:A71 @spec:§8.7.5 @decision:0024
  Scenario: Insufficient confidence can result in a silent contribution
    Given source observations below the confidence policy of a layer
    When the layer is generated
    Then the layer contributes silence rather than an invented melody

  @status:proposed @spec:A71 @spec:AI-13 @decision:0024 @decision:0027
  Scenario: Manual musical interpretation works without AI
    Given no AI model is installed
    When the operator sets the root, scale or custom pitch collection and a harmonic strategy manually
    Then the recipe validates and renders and the AI is neither required nor consulted

  @status:proposed @spec:A73 @spec:AI-13 @decision:0027
  Scenario: The AI never selects a scale for ambiguous tonality
    Given ambiguous tonal evidence and a request to match the key
    When the interpreter responds
    Then it reports the uncertainty or asks the operator, and does not assert a scale

  @status:proposed @spec:A82 @spec:§8.7.3 @decision:0024
  Scenario: An explicit song-level context outranks a conflicting inferred passage context
    Given an explicit song-level scale and an inferred passage-level scale that disagrees with it
    When the passage context is resolved
    Then the explicit song-level scale applies and the inferred passage scale is shown only as advice

  @status:proposed @spec:A82 @spec:§8.7.3 @decision:0024
  Scenario: Explicit layer and passage constraints apply in order of specificity
    Given explicit song, passage and layer constraints for the same field
    When the layer's context is resolved
    Then the layer constraint applies, then the passage constraint where the layer has none, then the song constraint

  @status:proposed @spec:A82 @spec:§8.7.3 @decision:0024
  Scenario: Precedence is applied per field
    Given an explicit tension setting and an inferred observed pitch collection
    When the context is resolved
    Then the explicit tension applies and the inferred pitch collection is still used for the field the operator did not set

  @status:proposed @spec:A82 @spec:§8.7.3 @decision:0024
  Scenario: Incompatible explicit constraints are visible and same-level conflicts refuse generation
    Given an explicit scale and an explicit custom pitch collection at different levels that exclude each other
    And two conflicting explicit scales at the same level
    When the contexts are resolved
    Then the incompatibility is shown with both sources and the higher-precedence explicit value applies meanwhile
    And generation that depends on the same-level conflict is refused until the operator chooses

  @status:proposed @spec:A82 @spec:§8.7.8 @decision:0024
  Scenario: A context change never alters a locked layer
    Given a locked rendered layer and a later change of the song or cue context
    When the change is applied
    Then the locked stem keeps its bytes and the layer is flagged with the fields in which its rendering context differs
    And nothing is regenerated automatically

  @status:proposed @spec:A82 @spec:§8.7.8 @spec:§8.6.3 @decision:0024
  Scenario: Only the layers the operator selects are regenerated after a context change
    Given a context change that makes several unlocked layers stale
    When the operator retains one layer, and unlocks and regenerates another
    Then only the regenerated layer changes and unrelated layers keep their bytes and identity

  @status:proposed @spec:A82 @spec:§8.7.8 @decision:0024
  Scenario: A context change invalidates dependent draft processing without regenerating
    Given unlocked draft layers that used the changed field
    When the context changes
    Then those layers are marked stale as dependent invalidation and none is regenerated until requested

  @status:proposed @spec:A82 @spec:§8.7.8 @decision:0024 @adr:0017
  Scenario: A context change on a published arrangement creates a draft only
    Given a published cue and its immutable build
    When the operator changes the musical context of the cue
    Then a draft is created and the published revision, its build and its stems are unchanged

  @status:proposed @spec:A82 @spec:§8.7.8 @spec:AI-13 @decision:0027
  Scenario: No AI operation bypasses precedence or locks
    Given a locked layer, an explicit operator constraint and an AI suggestion that conflicts with both
    When the AI proposes a context change and a regeneration
    Then the proposal is validated through the same commands, the explicit constraint outranks the suggestion and the locked layer is not unlocked, replaced or regenerated

  # ---- Song, cue and passage timing contexts (ADR 0040, Accepted). Planned, none implemented -------------------

  @status:planned @spec:A114 @adr:0040
  Scenario: Song-level, cue-level and passage-level timing contexts are separate
    Given a song with an opening prior, two cues and an authored landmark for the second verse
    When timing context is resolved for each
    Then the song level, the cue level and the landmark-anchored passage level are distinct and none assumes a single tempo for the whole song

  @status:planned @spec:A114 @adr:0040 @adr:0038
  Scenario: Silent intervals between cues are valid and a second cue never depends on one audio file for the song
    Given a song with three independent cues separated by arbitrary silence
    When the song is played
    Then each cue starts only on the operator's GO and timing knowledge may carry across the silence only within its validity bound

  @status:planned @spec:A114 @adr:0038 @adr:0039
  Scenario: Bounded estimation while silent happens only for an explicitly armed timing-sensitive song
    Given a timing-sensitive song explicitly armed in a mode that permits observation
    When Cue is silent between cues
    Then estimation is bounded, volatile and suspendable, no recording is made and no cue is recognised or triggered automatically

  @status:planned @spec:A114 @adr:0040
  Scenario: Selecting another song invalidates stale timing context
    Given timing context carried from song one
    When the operator selects song two
    Then the context of song one is discarded and never shapes a cue of song two
