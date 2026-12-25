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
    Then the operator's value applies and the inferred value remains visible as advice

  @status:proposed @spec:A71 @spec:§8.7.3 @decision:0024
  Scenario: Different passages of one song may use different harmonic contexts
    Given a song profile and a cue override with a different tonal centre
    When the contexts are resolved
    Then each passage uses the most specific applicable context and the profile does not force one tonality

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
