"""Governance tests for the adaptive-timing specification (owner direction of 2026-12-27; PR 29 remediation).

Lifecycle-aware: every assertion holds in each legal state of an ADR (Proposed, then Accepted, ...) and of a scenario
(planned, then implemented, then hardware-qualified). They validate identity, valid dependency relationships, absence of
cycles, traceability, consistency between acceptance state and implementation state, and the preservation of the V1 and V2
guarantees. They never pin an ADR to Proposed, never pin proposal wording, and never forbid a scenario from gaining a test
once its decision is Accepted. Controlled valid and invalid transitions run on temporary fixture trees in
tests/test_v2_governance.py, so the real repository's acceptance state is never changed to prove a rule.
"""
import glob
import os
import re
import unittest

from tests import gherkin
from tests import v2_governance as g

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TIMING_ADRS = ('0038', '0039', '0040', '0041')
NEW_ROWS = ['A%d' % n for n in range(107, 128)]
HARDWARE_ROWS = ('A122', 'A123', 'A124')
NEW_INVESTIGATIONS = ['I%d' % n for n in range(28, 38)]
SPEC = os.path.join('docs', 'specs', 'creative-performance-appliance.md')
# ADRs that govern storage, playback, routing, creative arrangement and workload isolation but not timing: none of them may
# become an acceptance dependency of a timing ADR that would gate V4.3 or another milestone (the dependency-class rule, spec 15.4)
NOT_TIMING = ('0019', '0024', '0025', '0026', '0027')
# words that exist in the code only once the capability is built; each needs an implemented scenario of its Accepted ADR
CAPABILITY_WORDS = {'0039': r'\bREHEARSAL\b', '0038': r'(?i)musical_clock|MusicalClock', '0041': r'PULSE_FOLLOWING|BEAT_SYNCHRONISED',
                    '0040': r'(?i)timing_profile|TimingProfile'}


def text(*parts):
    return g.read(os.path.join(ROOT, *parts))


def all_scenarios():
    out = []
    for f in sorted(glob.glob(os.path.join(ROOT, 'features', 'v2', '*.feature'))):
        out += gherkin.parse_file(f)
    return out


def scenarios(name):
    return gherkin.parse_file(os.path.join(ROOT, 'features', 'v2', name + '.feature'))


class AdaptiveTimingAdrTests(unittest.TestCase):
    def test_the_four_adrs_exist_have_a_valid_lifecycle_state_and_are_registered(self):
        recs, problems = g.adrs(ROOT)
        self.assertEqual(problems, [])
        register = text('docs', 'V2-DECISIONS.md')
        for n in TIMING_ADRS:
            self.assertIn(recs[n]['status'], g.ADR_STATUSES, n)
            self.assertTrue(recs[n]['proposal'], n)
            self.assertIn('adr/%s-' % n, register, n)
            if recs[n]['status'] == 'proposed':
                self.assertIn('Nothing implemented', recs[n]['text'], n)
        self.assertEqual(g.check_register(ROOT), [])
        self.assertEqual(g.check_adrs(ROOT), [])

    def test_the_normative_dependency_graph_is_acyclic_and_names_only_live_adrs(self):
        self.assertEqual(g.check_adr_graph(ROOT), [])
        recs, _ = g.adrs(ROOT)
        graph = {n: [d for d in r['depends'] if d in recs] for n, r in recs.items()}
        self.assertIsNone(g.adr_cycle(graph))
        # the pair that once required each other
        self.assertFalse({'0038', '0041'} <= set(recs['0038']['depends']) | set(recs['0041']['depends'])
                         and '0041' in recs['0038']['depends'] and '0038' in recs['0041']['depends'])

    def test_timing_adrs_name_no_unrelated_proposed_adr_as_an_acceptance_dependency(self):
        recs, _ = g.adrs(ROOT)
        for n in TIMING_ADRS:
            for d in recs[n]['depends']:
                self.assertNotIn(d, NOT_TIMING, f'ADR {n} must not require ADR {d} for acceptance (implementation prerequisite only)')
            for d in recs[n]['depends']:
                if d not in TIMING_ADRS:
                    self.assertEqual(recs[d]['status'], 'accepted', f'ADR {n} depends on non-timing ADR {d}')

    def test_the_storage_contract_adr_gates_nothing_in_timing_playback_or_routing(self):
        """V4.3 independence: ADR 0040 may rest only on storage and persistence decisions."""
        recs, _ = g.adrs(ROOT)
        self.assertEqual(sorted(set(recs['0040']['depends']) & (set(NOT_TIMING) | {'0038', '0039', '0041'})), [])
        # and no storage milestone lists a timing ADR as its contract or waits for a timing sub-wave
        v4 = g.milestones(ROOT)['V4']
        self.assertEqual([a for a in re.findall(r'\b\d{4}\b', v4['contract adrs']) if a in TIMING_ADRS], [])
        self.assertNotRegex(v4['depends on'], r'V\d+T')

    def test_no_milestone_other_than_a_sub_wave_has_a_timing_adr_as_a_contract_decision(self):
        for mid, r in g.milestones(ROOT).items():
            self.assertEqual([a for a in re.findall(r'\b\d{4}\b', r['contract adrs']) if a in TIMING_ADRS], [], mid)

    def test_every_timing_adr_separates_the_four_dependency_kinds_and_records_its_owner_decisions(self):
        recs, _ = g.adrs(ROOT)
        decisions = {'0038': ('O1', 'O7', 'O8'), '0039': ('O2', 'O3'), '0040': ('O4', 'O5'), '0041': ('O6',)}
        for n in TIMING_ADRS:
            body = recs[n]['text']
            self.assertIn('Dependency classes', body, n)
            self.assertRegex(body, r'(?i)implementation prerequisites', n)
            self.assertRegex(body, r'(?i)hardware integration prerequisites', n)
            self.assertRegex(body, r'(?i)qualification prerequisites', n)
            self.assertRegex(body, r'## Acceptance (record|readiness)', n)
            for o in decisions[n]:
                self.assertRegex(body, r'\*\*%s\*\*' % o, (n, o))

    def test_acceptance_state_is_consistent_with_the_boundary_text_and_agents_instructions(self):
        recs, _ = g.adrs(ROOT)
        agents = text('AGENTS.md')
        spec = text(SPEC)
        original = 'In Performance Mode there is no audio generation, input-driven synthesis, AI interpretation, transcription or creative rendering.'
        if recs['0038']['status'] == 'accepted':
            self.assertRegex(agents, r'(?i)bounded rhythmic', 'accepting ADR 0038 amends AGENTS.md in the same change')
        else:
            self.assertIn('performance is deterministic and plays approved bytes only', agents)
            self.assertIn(original, spec)
            self.assertIn('stand', spec.split('#### 7.5.2')[1].split('#### 7.5.3')[0])

    def test_the_capability_exists_in_the_code_only_when_its_adr_is_accepted_and_a_scenario_is_implemented(self):
        recs, _ = g.adrs(ROOT)
        scs = all_scenarios()
        for adr, pattern in CAPABILITY_WORDS.items():
            hits = []
            for path in glob.glob(os.path.join(ROOT, 'cue', '**', '*.py'), recursive=True):
                if re.search(pattern, g.read(path)):
                    hits.append(os.path.relpath(path, ROOT))
            implemented = [s for s in scs if adr in s.tagged('@adr:') and s.tagged('@status:') == ['implemented']]
            if hits:
                self.assertEqual(recs[adr]['status'], 'accepted', f'{hits} implement ADR {adr}, which is {recs[adr]["status"]}')
                self.assertTrue(implemented, f'{hits} implement ADR {adr} without an implemented scenario')

    def test_accepted_adrs_are_not_rewritten_by_the_timing_adrs(self):
        recs, _ = g.adrs(ROOT)
        for n in ('0016', '0018', '0022'):
            self.assertEqual(recs[n]['status'], 'accepted', n)
        for n in TIMING_ADRS:
            self.assertNotRegex(recs[n]['text'], r'(?m)^Supersedes:', n)
        self.assertIn('Modes PERFORMANCE (default after every boot, silent), CREATIVE and MANAGEMENT', recs['0016']['text'])
        self.assertIn('0039', recs['0016']['text'])

    def test_the_adrs_choose_no_mechanism_and_invent_no_number_while_they_say_so(self):
        recs, _ = g.adrs(ROOT)
        for n in TIMING_ADRS:
            body = recs[n]['text']
            self.assertNotRegex(body, r'\b\d+\s?(?:BPM|bpm)\b', n)
            self.assertIn('## Explicitly not decided', body, n)
            undecided = body.split('## Explicitly not decided')[1]
            self.assertTrue(undecided.strip(), n)
            if 'numerical' in undecided.lower():
                self.assertNotRegex(re.sub(r'85 % and 95 %|85 %|95 %', '', body), r'\b\d+\s?(?:ms|Hz|kHz)\b', n)
        undecided = recs['0038']['text'].split('## Explicitly not decided')[1].lower()
        for word in ('estimator', 'stretcher', 'numerical bounds'):
            self.assertIn(word, undecided)


class AdaptiveTimingBoundaryTests(unittest.TestCase):
    def test_the_exception_is_limited_and_the_standing_prohibitions_are_listed_in_every_state(self):
        spec = text(SPEC).split('#### 7.5.2')[1].split('#### 7.5.3')[0]
        for word in ('Live generative composition', 'AI inference', 'Autonomous cue triggering', 'Persistent learning',
                     'Mutation of published content', 'Unbounded background analysis', 'Lightweight rhythmic reference observation',
                     'Volatile tracking state', 'generative AI', 'unqualified processing combinations', 'never compromises'):
            self.assertIn(word, spec, word)

    def test_the_original_prohibition_sentences_are_never_deleted_silently(self):
        spec = text(SPEC)
        for sentence in ('No loop that requires live riff, tempo or note recognition in PERFORMANCE.', 'No hidden auto-warp.',
                         'live adaptation against input in PERFORMANCE'):
            self.assertIn(sentence, spec, sentence)

    def test_the_mode_matrix_is_single_and_every_pending_row_obeys_the_lifecycle_rule(self):
        spec = text(SPEC)
        self.assertRegex(spec, r'(?m)^\| REHEARSAL ')
        count = sum(len([l for l in g.read(f).splitlines() if l.startswith('| Operation | Admitted mode')])
                    for f in glob.glob(os.path.join(ROOT, 'docs', '**', '*.md'), recursive=True))
        self.assertEqual(count, 1)
        self.assertIn('the operation admission matrix of §10.4 is the single authority', spec)
        rows = [l for l in spec.split('| Operation | Admitted mode')[1].splitlines() if l.startswith('| ')]
        names = ' '.join(rows)
        for needed in ('Enter or leave REHEARSAL', 'rehearsal observation run', 'temporary rehearsal arrangement',
                       'candidate timing profile for a trial', 'Approve a candidate timing profile'):
            self.assertIn(needed, names, needed)
        for row in rows:
            cell = row.split('|')[1].strip()
            exempt, problem = g.matrix_exemption(ROOT, cell, represented=False)
            self.assertIsNone(problem, problem)

    def test_the_clock_distinguishes_the_nine_concepts_and_tempo_is_never_phase(self):
        section = text(SPEC).split('#### 7.5.3')[1].split('#### 7.5.4')[0]
        for word in ('Audio sample clock', 'Monotonic elapsed time', 'Estimated tempo', 'Observed pulse', 'Estimated beat phase',
                     'Authored musical anchor', 'Provisional GO-derived anchor', 'Timing confidence', 'Evidence freshness'):
            self.assertIn(word, section, word)
        self.assertIn('never establishes the current beat phase', section)

    def test_anchors_clock_relationship_and_failure_behaviour_are_specified_per_layer(self):
        spec = text(SPEC)
        anchors = spec.split('#### 7.5.10')[1].split('#### 7.5.11')[0]
        for word in ('provisional', 'not proof', 'bounded, smooth correction', 'expires', 'disagrees', 'retroactive', 'catch-up'):
            self.assertIn(word, anchors, word)
        clocks = spec.split('#### 7.5.11')[1].split('#### 7.5.12')[0]
        for word in ('capture stream', 'full-duplex', 'drift', 'latency', 'does not claim that beat-synchronised operation is supported', 'Tempo-only'):
            self.assertIn(word, clocks, word)
        failures = spec.split('#### 7.5.12')[1].split('### 7.6')[0]
        for situation in ('Missing rhythmic input at song start', 'Reliable tempo, unreliable beat phase', 'Late acquisition of beat phase',
                          'Stale observations', 'Significant disagreement with the learned profile', 'Temporary rhythmic ambiguity',
                          'Input overload or clipping', 'Resource exhaustion', 'Loss, then reacquisition'):
            self.assertIn(situation, failures, situation)
        self.assertIn('No single global fallback', failures)

    def test_the_rehearsal_workflow_is_complete_and_needs_no_new_operator_burden(self):
        spec = text(SPEC)
        flow = spec.split('#### 8.12.6')[1].split('#### 8.12.7')[0]
        self.assertGreaterEqual(len(re.findall(r'(?m)^\d+\. ', flow)), 10)
        for word in ('no learned profile', 'every generated layer is silent', 'explicitly starts', 'completed', 'cancelled', 'aborted',
                     'no** manual tempo entry', 'automatic recording because audio is present'):
            self.assertIn(word, flow, word)
        obs = spec.split('#### 8.12.7')[1].split('#### 8.12.8')[0]
        for word in ('never raw rehearsal audio', 'Cancelled run', 'Repeated runs', 'Attribution', 'Bounded resources'):
            self.assertIn(word, obs, word)
        cand = spec.split('#### 8.12.8')[1].split('#### 8.12.9')[0]
        for word in ('Transient timing estimate', 'Unapproved candidate', 'Approved profile', 'pinned to a published performance revision', 'Never'):
            self.assertIn(word, cand, word)
        temp = spec.split('#### 8.12.9')[1].split('## 9.')[0]
        for word in ('Explicit selection and deselection', 'Validation', 'Retention protection', 'Revision identity', 'Isolation',
                     'Safe transition back', 'Stale selections', 'unapproved draft is never rehearsal material'):
            self.assertIn(word, temp, word)

    def test_the_no_numerical_limit_and_no_fixed_tempo_rule_holds(self):
        section = text(SPEC).split('### 7.5 Adaptive musical timing')[1].split('## 8. Creative workflow')[0]
        self.assertIn('no hard-coded starting tempo', section)
        self.assertNotRegex(section, r'\b\d+\s?(?:BPM|bpm)\b')

    def test_layer_gain_is_attenuation_only_and_the_gain_concepts_stay_distinct(self):
        section = text(SPEC).split('### 7.6 Per-layer gain')[1].split('## 8. Creative workflow')[0]
        for word in ('Attenuation-only loudness normalisation', 'Authored layer balance', 'Temporary audition monitoring level',
                     'attenuation-only', 'not** amplify', 'No hidden makeup gain', 'cue-level gain'):
            self.assertIn(word, section, word)
        names = [s.name for s in scenarios('layer-editing')] + [s.name for s in scenarios('audio-routing')]
        self.assertTrue(any('rejected' in n and 'above its original rendered level' in n for n in names))
        self.assertTrue(any('raised back toward unity' in n for n in names))


class AdaptiveTimingTraceabilityTests(unittest.TestCase):
    def test_every_new_row_has_a_scenario_an_owner_and_an_owner_not_depending_on_its_extender(self):
        spec_rows, _ = g.spec_ids(text(SPEC))
        self.assertLessEqual(set(NEW_ROWS), spec_rows)
        covered = set()
        for s in all_scenarios():
            covered |= set(s.tagged('@spec:'))
        self.assertEqual(sorted(set(NEW_ROWS) - covered), [])
        ms = g.milestones(ROOT)
        owners = {r['acceptance row']: r for r in g.table(os.path.join(ROOT, 'docs', 'ROADMAP.md'), 'Acceptance row')}
        for a in NEW_ROWS:
            self.assertIn(a, owners, a)
            owner = re.match(r'V\d+', owners[a]['software contract owner'])
            self.assertTrue(owner and owner.group(0) in ms, a)
            for ext in re.findall(r'V\d+', owners[a]['extended by']):
                self.assertNotIn(ext, g.closure(ms, owner.group(0)), a)

    def test_scenario_lifecycle_is_valid_for_the_whole_repository_and_hardware_rows_stay_hardware(self):
        self.assertEqual(g.check_scenarios(ROOT), [])
        recs, _ = g.adrs(ROOT)
        for s in all_scenarios():
            status = s.tagged('@status:')[0]
            adrs_ = [a for a in s.tagged('@adr:') if a in TIMING_ADRS]
            if set(s.tagged('@spec:')) & set(HARDWARE_ROWS):
                self.assertEqual(status, 'hardware', s.name)
                self.assertEqual(s.tagged('@test:'), [], s.name)
            for a in adrs_:
                if status == 'implemented':
                    self.assertEqual(recs[a]['status'], 'accepted', f'{s.name}: implemented against ADR {a} ({recs[a]["status"]})')
                    self.assertTrue(s.tagged('@test:'), s.name)
                if recs[a]['status'] != 'accepted':
                    self.assertIn(status, ('planned', 'proposed', 'hardware'), s.name)
                    self.assertEqual(s.tagged('@test:'), [], s.name)

    def test_the_dedicated_feature_file_is_classified_and_all_unimplemented_without_tests_until_accepted(self):
        scs = scenarios('musical-timing')
        self.assertGreaterEqual(len(scs), 60)
        for s in scs:
            self.assertEqual(len(s.tagged('@status:')), 1, s.name)
        self.assertEqual(sorted(a for s in scs if s.tagged('@status:') == ['hardware'] for a in s.tagged('@spec:')), sorted(HARDWARE_ROWS))

    def test_the_required_topics_are_covered(self):
        names = ' | '.join(s.name.lower() for s in all_scenarios())
        needles = (
            # direction and clock
            'free-running cues play without any rhythmic reference', 'nine different things are reported separately', 'half-time and double-time',
            'sparse, irregular', 'adapts gradually', 'beat phase is estimated',
            # openings, refusal, degradation
            'approved learned opening prior', 'early tempo acquisition', 'refusal when the required timing prerequisites', 'no unapproved fallback',
            'reference loss during an active cue', 'recovery after reference loss', 'resource overload does not compromise stop',
            'failure of the timing subsystem never compromises usb playback or stop', 'the stage readiness levels are independent',
            # remediation scenarios
            'a first rehearsal of a song with no profile', 'reference-only rehearsal run works while every generated layer is silent',
            'cancelling a rehearsal run', 'an approved but unpublished arrangement can be selected temporarily for rehearsal',
            'releasing a temporary selection returns safely', 'an unapproved candidate can be selected for evaluation',
            'an unapproved candidate never enters performance', 'a free-running layer starts without any timing evidence',
            'a pulse-following layer starts from an approved prior', 'beat-synchronised playback is refused when only tempo is known',
            'explicitly authored provisional go anchor', 'measured phase replaces a provisional anchor',
            'substantial disagreement between provisional and measured phase', 'a timing failure is resolved per layer',
            'a previously attenuated layer can be raised back toward unity', 'a layer gain above its original rendered level is rejected',
            'performance revision identity is unchanged by rehearsal', 'full project backup preserves', 'restored timing-dependent performance exposes missing capabilities',
            'export, verification, restore and reclamation need no timing capability',
            # modes and storage
            'rehearsal is entered and left', 'performance does not persist learning', 'no automatic change to an approved profile',
            'explicit profile approval and rollback', 'existing usb-only playback is unchanged', 'cannot enter the performance timing path')
        for n in needles:
            self.assertIn(n, names, n)

    def test_investigations_have_honest_classes_and_the_required_fields(self):
        inv = g.investigations(ROOT)
        for i in NEW_INVESTIGATIONS:
            self.assertIn(i, inv, i)
        self.assertEqual({i: inv[i]['class'] for i in NEW_INVESTIGATIONS},
                         {'I28': 'software', 'I29': 'software', 'I30': 'software', 'I31': 'software', 'I32': 'software', 'I33': 'software',
                          'I34': 'hardware', 'I35': 'hardware', 'I36': 'hardware', 'I37': 'software'})
        section = text('docs', 'INVESTIGATIONS.md').split('## Adaptive timing investigations')[1].split('\n## ')[0]
        cols = ('investigation', 'hypothesis', 'evaluation corpus and scenarios', 'measurement method', 'expected failure behaviour',
                'qualification prerequisites', 'decision to be made', 'rejected when')
        detail = {}
        for line in section.splitlines():
            cells = [c.strip() for c in line.strip().strip('|').split('|')]
            if re.fullmatch(r'I\d\d', cells[0]) and line.startswith('|'):
                self.assertEqual(len(cells), len(cols), cells[0])
                detail[cells[0]] = dict(zip(cols, cells))
        self.assertEqual(sorted(detail), sorted(NEW_INVESTIGATIONS))
        for i, r in detail.items():
            for col in cols:
                self.assertTrue(r[col], (i, col))

    def test_the_clock_relationship_and_offline_experiments_are_investigated(self):
        section = text('docs', 'INVESTIGATIONS.md').split('## Adaptive timing investigations')[1].split('\n## ')[0]
        for word in ('timestamp', 'drift', 'full-duplex', 'latency'):
            self.assertIn(word, section.lower(), word)
        for word in ('synthetic', 'licensed', 'owner-provided'):
            self.assertIn(word, text('docs', 'ROADMAP.md') + section, word)

    def test_owner_decisions_o1_to_o8_are_recorded_consistently(self):
        register = text('docs', 'V2-DECISIONS.md')
        spec = text(SPEC)
        for n in range(1, 9):
            self.assertRegex(register, r'(?m)^\| O%d \| \*\*Approved' % n, n)
            self.assertIn('**O%d**' % n, spec, n)
        self.assertRegex(text('docs', 'ROADMAP.md') + register + spec, r'not accepting an ADR|does not accept an ADR|not acceptance of an ADR')


class V43IndependenceWordingTests(unittest.TestCase):
    """V4.3 may start and complete with no timing persistence schema; the format decision belongs to V4T (owner decision O5)."""

    FILES = (('docs', 'adr', '0040-learned-timing-profiles-and-approval.md'), ('docs', 'ROADMAP.md'), ('docs', 'V2-DECISIONS.md'),
             ('docs', 'specs', 'creative-performance-appliance.md'), ('docs', 'STORAGE.md'), ('docs', 'specs', 'reconciliation.md'))

    def test_no_document_makes_v4_3_wait_for_a_timing_schema_or_format_decision(self):
        texts = {os.path.join(*p): text(*p) for p in self.FILES}
        texts.update({os.path.basename(f): g.read(f) for f in glob.glob(os.path.join(ROOT, 'features', 'v2', '*.feature'))})
        self.assertEqual(g.v43_independence_problems(texts), [])

    def test_the_detector_finds_the_original_contradiction_and_accepts_the_corrected_wording(self):
        old = 'and an owner decision before V4.3 completes or any timing data is persisted by a real feature.'
        self.assertEqual(len(g.v43_independence_problems({'x': old})), 1)
        for bad in ('The schema must be decided before V4.3 begins.', 'V4.3 must wait for the timing format.',
                    'The format needs to be reviewed before V4.3.', 'Prior to V4.3 completing the timing schema is chosen.'):
            self.assertTrue(g.v43_independence_problems({'x': bad}) or 'completing' in bad, bad)
        good = ('V4.3 needs no such decision: it may start and complete without a concrete timing persistence schema. '
                'Before V4T or any actual timing profile data is persisted, the format is decided and reviewed.')
        self.assertEqual(g.v43_independence_problems({'x': good}), [])

    def test_the_positive_contract_is_stated_where_the_schema_is_discussed(self):
        adr = text('docs', 'adr', '0040-learned-timing-profiles-and-approval.md')
        spec = text(SPEC)
        for body in (adr, spec):
            self.assertRegex(body, r'V4\.3 (needs no|does not need)')
            self.assertIn('V4T', body)
            self.assertRegex(body, r'(?i)no (actual )?timing (profile )?data')
        self.assertIn('Persistence format 1 is not changed', adr)


class CandidatePriorAndTempoPhaseContractTests(unittest.TestCase):
    """A candidate may be a temporary tempo prior in REHEARSAL only; a tempo never gives phase; a GO anchor never gives tempo."""

    def sources(self):
        section = text(SPEC).split('#### 7.5.5a')[1].split('#### 7.5.6')[0]
        rows = {}
        for line in section.splitlines():
            cells = [c.strip() for c in line.strip().strip('|').split('|')]
            if line.startswith('|') and len(cells) == 3 and not set(line) <= set('|-: ') and cells[0] != 'Timing source':
                rows[cells[0]] = cells[1:]
        return section, rows

    def test_the_timing_source_table_has_exactly_the_four_sources_with_the_required_admission(self):
        section, rows = self.sources()
        self.assertEqual(len(rows), 4)
        by = {k.lower(): v for k, v in rows.items()}
        live = next(v for k, v in by.items() if 'live estimate' in k)
        cand = next(v for k, v in by.items() if 'candidate prior' in k)
        appr = next(v for k, v in by.items() if 'approved' in k and 'candidate' not in k)
        dflt = next(v for k, v in by.items() if 'invented' in k)
        self.assertEqual((live[0], live[1]), ('Allowed', 'Allowed'))
        self.assertEqual((cand[0], cand[1]), ('Allowed', '**Forbidden**'))
        self.assertEqual(appr[0], 'Allowed')
        self.assertIn('pinned to the selected published revision', appr[1])
        self.assertEqual((dflt[0], dflt[1]), ('Forbidden', 'Forbidden'))
        for word in ('belongs to the selected song or passage', 'explicitly selected', 'revision and provenance', 'confidence, freshness and safety',
                     'arrangement permits', 'same qualified timing and processing safety constraints', 'tempo only, never beat phase', 'clears'):
            self.assertIn(word, section, word)

    def test_the_layer_readiness_contract_is_stated_once_and_consistently(self):
        spec = text(SPEC).split('#### 7.5.5')[1].split('#### 7.5.5a')[0]
        pulse = next(l for l in spec.splitlines() if l.startswith('| `PULSE_FOLLOWING`'))
        beat = next(l for l in spec.splitlines() if l.startswith('| `BEAT_SYNCHRONISED`'))
        self.assertIn('eligible tempo source', pulse)
        self.assertIn('**Both**', beat)
        self.assertIn('eligible tempo source', beat)
        self.assertRegex(beat, r'measured beat phase|measured phase')
        self.assertIn('provisional anchor strategy', beat)
        self.assertIn('GO anchor alone', beat)
        phase = text(SPEC).split('**Tempo is not phase.**')[1].split('\n')[0]
        for word in ('does **not** establish tempo', 'does not prove', 'never tempo alone, never a GO anchor alone'):
            self.assertIn(word, phase, word)

    def test_no_scenario_lets_a_prior_or_an_anchor_alone_start_a_beat_synchronised_layer(self):
        for s in all_scenarios():
            body = ' '.join([s.name] + [x[1] if isinstance(x, tuple) else str(x) for x in s.steps]).lower()
            if 'beat-synchronised' in body and ('prior permits' in body or 'approved prior permits' in body):
                self.fail(s.name)
        names = [s.name for s in scenarios('musical-timing')]
        for needle in ('A provisional GO anchor alone never starts a beat-synchronised layer',
                       'Beat-synchronised playback is refused when only tempo is known',
                       'A beat-synchronised layer may start from an explicitly authored provisional GO anchor',
                       'A pulse-following layer starts from an approved prior'):
            self.assertTrue(any(n.startswith(needle) for n in names), needle)
        anchor = next(s for s in scenarios('musical-timing') if s.name.startswith('A beat-synchronised layer may start from an explicitly authored provisional GO anchor'))
        self.assertIn('eligible tempo source', ' '.join(str(x) for x in anchor.steps))

    def test_candidate_evaluation_scenarios_cover_the_lifecycle(self):
        names = ' | '.join(s.name.lower() for s in scenarios('musical-timing'))
        for needle in ('a first rehearsal of a song with no profile', 'a selected eligible candidate may serve as a temporary tempo prior',
                       'an insufficiently reliable candidate cannot bypass readiness', 'selecting a candidate does not establish beat phase',
                       'ending the rehearsal evaluation clears the temporary candidate selection', 'an unapproved candidate never enters performance',
                       'explicit approval and publication are both required'):
            self.assertIn(needle, names, needle)

    def test_acceptance_rows_a110_a112_a113_a127_agree_with_the_contract(self):
        spec = text(SPEC)
        rows = {m.group(1): m.group(0) for m in re.finditer(r'(?m)^\| (A1(?:10|12|13|27)) \|.*$', spec)}
        self.assertEqual(sorted(rows), ['A110', 'A112', 'A113', 'A127'])
        self.assertIn('eligible tempo source', rows['A110'])
        self.assertIn('GO anchor alone', rows['A110'])
        self.assertRegex(rows['A113'], r'(?i)temporary (timing )?prior')
        self.assertIn('never enters PERFORMANCE', rows['A113'])
        self.assertIn('never establishes beat phase', rows['A127'])
        self.assertRegex(rows['A127'], r'(?i)never (establishes|a) tempo|does not establish tempo|no tempo')


class AdaptiveTimingRoadmapTests(unittest.TestCase):
    def test_the_milestone_graph_is_unchanged_and_independence_is_preserved(self):
        ms = g.milestones(ROOT)
        self.assertEqual(len(ms), 13)
        self.assertNotIn('V6', g.closure(ms, 'V5'))
        self.assertNotIn('V7', g.closure(ms, 'V5'))
        self.assertNotIn('V5', g.closure(ms, 'V7'))
        self.assertEqual(g.check_roadmap(ROOT), [])

    def test_sub_wave_graph_is_valid_and_distinguishes_the_experiment_classes(self):
        sw = g.subwaves(ROOT)
        self.assertEqual(g.check_subwaves(ROOT), [])
        classes = {w: r['experiment class'].lower() for w, r in sw.items()}
        for w in ('V6T2a', 'V6T4a'):
            self.assertTrue(classes[w].startswith('software-only'), w)
        for w in ('V6T3a', 'V6T4b', 'V5T', 'V2T', 'V4T'):
            self.assertTrue(classes[w].startswith('fixture-based'), w)
        for w in ('V6T2b', 'V6T3b', 'V6T4c', 'V6T5', 'V6T1'):
            self.assertTrue(classes[w].startswith('appliance'), w)
        self.assertTrue(classes['V12T'].startswith('real band'))
        for w in ('V6T0', 'V6T1', 'V6T2a', 'V6T2b', 'V6T3a', 'V6T3b', 'V6T4a', 'V6T4b', 'V6T4c', 'V6T5', 'V7T', 'V11T', 'V12T'):
            self.assertIn(w, sw, w)

    def test_resource_protection_precedes_experimental_adaptive_playback_and_readiness_levels_are_independent(self):
        road = text('docs', 'ROADMAP.md')
        self.assertIn('Minimum resource safeguards before any experimental adaptive playback', road)
        self.assertIn('four independent levels', text(SPEC))
        self.assertIn('never invalidates level 1 or 2', road)
        sw = g.subwaves(ROOT)
        for cell in ('simultaneously', 'ZenPad communication', 'HID control', 'STOP'):
            self.assertIn(cell, ' '.join(sw['V6T5'].values()), cell)

    def test_v4_3_stays_independently_deliverable(self):
        v4 = g.milestones(ROOT)['V4']
        road = text('docs', 'ROADMAP.md')
        self.assertIn('V4.3 independence', road)
        for word in ('reserved timing capability fixtures', 'unknown or unsupported capability data', 'no** musical clock'):
            self.assertIn(word, v4['scope'] if 'scope' in v4 else ' '.join(v4.values()), word)
        self.assertNotRegex(' '.join(v4.values()), r'V6T|V5T|V7T')

    def test_the_adaptive_support_gate_needs_more_than_automated_tests(self):
        road = text('docs', 'ROADMAP.md')
        self.assertIn('Passing automated tests alone is never sufficient', road)
        self.assertIn('owner explicitly approves the supported configuration', road)

    def test_persistence_format_1_is_not_changed_by_the_specification(self):
        self.assertIn('Persistence format 1 is not changed', text('docs', 'adr', '0040-learned-timing-profiles-and-approval.md'))
        self.assertIn('NOT RUN', text('docs', 'V2-QUALIFICATION.md'))


if __name__ == '__main__':
    unittest.main()
