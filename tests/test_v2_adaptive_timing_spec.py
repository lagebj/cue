"""Governance tests for the adaptive-timing specification refinement (2026-12-27).

Structural and lifecycle-aware, like tests/test_v2_features.py: they check that the refinement is recorded as Proposed, keeps the
existing boundary, is traceable and implements nothing. They never pin an ADR's future status beyond 'not silently Accepted by this
change' for the ADRs they name as unaccepted, and they say nothing about hardware or concert readiness.
"""
import glob
import os
import re
import unittest

from tests import gherkin
from tests import v2_governance as g

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
NEW_ADRS = ('0038', '0039', '0040', '0041')
NEW_ROWS = ['A%d' % n for n in range(107, 125)]
NEW_INVESTIGATIONS = ['I%d' % n for n in range(28, 38)]
SPEC = os.path.join('docs', 'specs', 'creative-performance-appliance.md')


def text(*parts):
    return g.read(os.path.join(ROOT, *parts))


def scenarios(name):
    return gherkin.parse_file(os.path.join(ROOT, 'features', 'v2', name + '.feature'))


class AdaptiveTimingAdrTests(unittest.TestCase):
    def test_the_four_adrs_exist_are_proposed_and_registered(self):
        recs, problems = g.adrs(ROOT)
        self.assertEqual(problems, [])
        register = text('docs', 'V2-DECISIONS.md')
        for n in NEW_ADRS:
            self.assertEqual(recs[n]['status'], 'proposed', n)
            self.assertTrue(recs[n]['proposal'], n)
            self.assertIn('adr/%s-' % n, register, n)
            self.assertIn('Nothing implemented', recs[n]['text'], n)

    def test_accepted_adrs_are_not_rewritten_and_no_unrelated_adr_is_accepted(self):
        recs, _ = g.adrs(ROOT)
        for n in ('0016', '0018', '0022'):
            self.assertEqual(recs[n]['status'], 'accepted', n)
        for n in ('0019', '0024', '0025', '0026', '0027', '0033'):
            self.assertEqual(recs[n]['status'], 'proposed', n)
        for n in NEW_ADRS:
            self.assertNotRegex(recs[n]['text'], r'(?m)^Supersedes:', n)
        # ADR 0016 only gains a pointer and keeps its decision text
        self.assertIn('0039', recs['0016']['text'])
        self.assertIn('Modes PERFORMANCE (default after every boot, silent), CREATIVE and MANAGEMENT', recs['0016']['text'])
        self.assertNotIn('Creative Session', recs['0016']['text'])

    def test_the_adrs_choose_no_mechanism_and_no_number(self):
        recs, _ = g.adrs(ROOT)
        for n in NEW_ADRS:
            body = recs[n]['text'].split('## Explicitly not decided')[1].lower()
            self.assertTrue(body.strip(), n)
        undecided = recs['0038']['text'].split('## Explicitly not decided')[1].lower()
        for word in ('estimator', 'stretcher', 'numerical bounds', 'schema'):
            self.assertIn(word, undecided)
        for n in NEW_ADRS:
            self.assertNotRegex(recs[n]['text'], r'\b\d+\s?(?:BPM|bpm)\b', n)

    def test_contract_gates_wait_for_no_hardware_investigation(self):
        self.assertEqual(g.check_register(ROOT), [])
        self.assertEqual(g.check_roadmap(ROOT), [])


class AdaptiveTimingBoundaryTests(unittest.TestCase):
    def test_the_existing_prohibitions_are_preserved_not_deleted(self):
        spec = text(SPEC)
        self.assertIn('In Performance Mode there is no audio generation, input-driven synthesis, AI interpretation, transcription or creative rendering.', spec)
        self.assertIn('No loop that requires live riff, tempo or note recognition in PERFORMANCE.', spec)
        self.assertIn('live adaptation against input in PERFORMANCE', spec)
        self.assertIn('No hidden auto-warp.', spec)
        self.assertIn('the sentence above stands until the owner accepts it', spec)

    def test_still_prohibited_and_newly_proposed_are_both_listed(self):
        spec = text(SPEC)
        for word in ('Live generative composition', 'AI inference', 'Autonomous cue triggering', 'Persistent learning', 'Mutation of published content',
                     'Unbounded background analysis', 'Lightweight rhythmic reference observation', 'Volatile tracking state'):
            self.assertIn(word, spec, word)

    def test_modes_are_reconciled_and_the_matrix_stays_single(self):
        spec = text(SPEC)
        self.assertIn('| REHEARSAL *(proposed, ADR 0039)* |', spec)
        self.assertIn('Not a creative-generation mode', spec)
        count = sum(len([l for l in g.read(f).splitlines() if l.startswith('| Operation | Admitted mode')])
                    for f in glob.glob(os.path.join(ROOT, 'docs', '**', '*.md'), recursive=True))
        self.assertEqual(count, 1)
        self.assertIn('the operation admission matrix of §10.4 is the single authority', spec)

    def test_no_numerical_limit_or_fixed_tempo_is_proposed(self):
        section = text(SPEC).split('### 7.5 Adaptive musical timing')[1].split('## 8. Creative workflow')[0]
        self.assertIn('No value is proposed', section)
        self.assertNotRegex(section, r'\b\d+\s?(?:BPM|bpm)\b')
        self.assertIn('no hard-coded starting tempo', section)

    def test_the_gain_concepts_stay_distinct_and_no_amplification_is_approved(self):
        section = text(SPEC).split('### 7.6 Per-layer gain')[1].split('## 8. Creative workflow')[0]
        for word in ('Attenuation-only loudness normalisation', 'Authored layer balance', 'Temporary audition monitoring level'):
            self.assertIn(word, section)
        self.assertIn('not permission for unrestricted amplification', section)
        self.assertIn('none is proposed here', section)


class AdaptiveTimingTraceabilityTests(unittest.TestCase):
    def test_every_new_row_has_a_scenario_an_owner_and_a_software_owner_not_depending_on_its_extender(self):
        spec_rows, _ = g.spec_ids(text(SPEC))
        self.assertLessEqual(set(NEW_ROWS), spec_rows)
        covered = set()
        for f in glob.glob(os.path.join(ROOT, 'features', 'v2', '*.feature')):
            for s in gherkin.parse_file(f):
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

    def test_the_dedicated_feature_file_is_planned_or_hardware_only_and_claims_no_test(self):
        scs = scenarios('musical-timing')
        self.assertGreaterEqual(len(scs), 40)
        for s in scs:
            self.assertEqual(len(s.tagged('@status:')), 1, s.name)
            self.assertIn(s.tagged('@status:')[0], ('planned', 'hardware'), s.name)
            self.assertEqual(s.tagged('@test:'), [], s.name)
        self.assertEqual(sorted(a for s in scs if s.tagged('@status:') == ['hardware'] for a in s.tagged('@spec:')), ['A122', 'A123', 'A124'])

    def test_no_new_scenario_in_any_file_is_implemented_or_claims_a_test_for_the_new_rows(self):
        for f in glob.glob(os.path.join(ROOT, 'features', 'v2', '*.feature')):
            for s in gherkin.parse_file(f):
                if set(s.tagged('@spec:')) & set(NEW_ROWS):
                    self.assertIn(s.tagged('@status:')[0], ('planned', 'hardware'), s.name)
                    self.assertEqual(s.tagged('@test:'), [], s.name)

    def test_the_thirty_four_required_topics_are_covered(self):
        names = ' | '.join(s.name.lower() for f in glob.glob(os.path.join(ROOT, 'features', 'v2', '*.feature')) for s in gherkin.parse_file(f))
        needles = ('free-running cues play without any rhythmic reference', 'follows sufficient rhythmic evidence', 'approved learned opening prior', 'early tempo acquisition',
                   'adapts gradually', 'beat phase is estimated', 'half-time and double-time', 'sparse, irregular', 'reference loss during an active cue', 'recovery after reference loss',
                   'refusal when the required timing prerequisites', 'no unapproved fallback', 'free-running and adaptive layers play together', 'bus a and bus b play simultaneously',
                   'existing usb-only playback is unchanged', 'rehearsal is entered and left', 'repeated rehearsals improve', 'unreliable or anomalous observations',
                   'performance does not persist learning', 'no automatic change to an approved profile', 'explicit profile approval and rollback', 'song-level, cue-level and passage-level',
                   'rehearsal repetition and navigation', 'silent intervals between cues', 'recommends a timing behaviour', 'adjusts the gain of each enabled layer', 'audition-only gain',
                   'reuse every unchanged stem', 'published gains are pinned', 'combined output headroom', 'resource overload does not compromise stop', 'full project backup preserves',
                   'restored timing-dependent performance exposes missing capabilities', 'cannot enter the performance timing path')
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

    def test_the_roadmap_adds_sub_waves_without_changing_the_milestone_graph(self):
        ms = g.milestones(ROOT)
        self.assertEqual(len(ms), 13)
        road = text('docs', 'ROADMAP.md')
        for w in ('V6T1', 'V6T2', 'V6T3', 'V6T4', 'V6T5', 'V7T', 'V11T', 'V12T'):
            self.assertIn(w, road, w)
        self.assertNotIn('V6', g.closure(ms, 'V5'))
        self.assertNotIn('V7', g.closure(ms, 'V5'))
        self.assertNotIn('V5', g.closure(ms, 'V7'))
        self.assertIn('do not silently expand V6', road)

    def test_the_refinement_is_recorded_as_specification_only(self):
        road = text('docs', 'ROADMAP.md')
        self.assertIn('specification and architecture only', road)
        self.assertIn('no V4.3, no V5, no hardware evidence', road)
        self.assertIn('Persistence format 1 is not changed', text(SPEC) + text('docs', 'adr', '0040-learned-timing-profiles-and-approval.md'))
        self.assertIn('NOT RUN', text('docs', 'V2-QUALIFICATION.md'))
        self.assertIn('Nothing run', text('docs', 'V2-QUALIFICATION.md'))


if __name__ == '__main__':
    unittest.main()
