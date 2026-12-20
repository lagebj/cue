"""Traceability of the real V2 documents: ADRs, decision register, roadmap, investigations and scenarios.

Documentation contract only: it does not execute scenarios, and a pass says nothing about planned behaviour or
hardware. It is lifecycle-aware (see tests/v2_governance.py and tests/test_v2_governance.py): accepting an ADR,
adding one or promoting a scenario never needs a change to this file.
"""
import os
import unittest

from tests import gherkin, v2_governance as g

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


class V2RepositoryTraceabilityTests(unittest.TestCase):
    def assertClean(self, problems):
        self.assertEqual(problems, [], '\n' + '\n'.join(problems))

    def test_adr_set_is_consistent(self):
        self.assertClean(g.check_adrs(ROOT))

    def test_decision_register_matches_the_adrs_and_investigation_classes(self):
        self.assertClean(g.check_register(ROOT))

    def test_roadmap_dependencies_and_gates_are_consistent(self):
        self.assertClean(g.check_roadmap(ROOT))

    def test_scenarios_are_classified_and_traceable(self):
        scenarios = g.v2_scenarios(ROOT)
        self.assertGreater(len(scenarios), 40)
        self.assertClean(g.check_scenarios(ROOT, scenarios))

    def test_every_scenario_keyword_line_is_parsed(self):
        import glob
        import re
        for path in glob.glob(os.path.join(ROOT, 'features', '**', '*.feature'), recursive=True):
            text = g.read(path)
            keywords = re.findall(r'(?m)^\s*(?:Scenario Outline|Scenario Template|Scenario|Example)\s*:', text)
            self.assertEqual(len(keywords), len(gherkin.parse(text, path)), path)

    def test_mandatory_dependency_constraints(self):
        ms = g.milestones(ROOT)
        names = {k: v['milestone'].lower() for k, v in ms.items()}

        def find(word):
            hits = [k for k, n in names.items() if word in n]
            self.assertEqual(len(hits), 1, word)
            return hits[0]
        domain, ctrl, loud = find('domain model'), find('controller protocol'), find('loudness')
        storage, composite = find('asset management'), find('composite cue')
        physical, capture = find('physical multichannel'), find('audio input capture')
        basic, advanced = find('basic instruments'), find('expanded recipes')
        ai, phone, final = find('local ai'), find('dedicated smartphone'), find('integrated rehearsal')
        self.assertEqual(len(ms), 13)  # V0..V12
        closure = lambda m: g.closure(ms, m)
        for m in (domain, ctrl, loud, storage, composite, capture, basic, advanced, ai):
            self.assertNotIn(phone, closure(m), f'{m} must not depend on the smartphone')
        for m in (composite, capture, basic, advanced, storage):
            self.assertNotIn(physical, closure(m), f'{m} must not depend on physical multichannel integration')
        for m in (capture, basic, advanced):
            self.assertNotIn(ai, closure(m), f'{m} must not depend on AI')
        self.assertNotIn(advanced, closure(basic))
        self.assertIn(storage, closure(capture))
        for m in (domain, ctrl, loud, storage, composite, capture, basic, advanced):
            self.assertTrue(ms[m]['hardware to progress'].lower().startswith('none'), m)
        self.assertTrue({phone, physical, ai} <= closure(final))


if __name__ == '__main__':
    unittest.main()
