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
        ai, phone, final = find('local ai'), find('management device'), find('integrated rehearsal')
        self.assertEqual(len(ms), 13)  # V0..V12
        closure = lambda m: g.closure(ms, m)
        for m in (domain, ctrl, loud, storage, composite, capture, basic, advanced, ai):
            self.assertNotIn(phone, closure(m), f'{m} must not depend on the management device')
        for m in (composite, capture, basic, advanced, storage):
            self.assertNotIn(physical, closure(m), f'{m} must not depend on physical multichannel integration')
        for m in (capture, basic, advanced):
            self.assertNotIn(ai, closure(m), f'{m} must not depend on AI')
        self.assertNotIn(advanced, closure(basic))
        self.assertIn(storage, closure(capture))
        for m in (domain, ctrl, loud, storage, composite, capture, basic, advanced):
            self.assertTrue(ms[m]['hardware to progress'].lower().startswith('none'), m)
        self.assertTrue({phone, physical, ai} <= closure(final))


class V2HoldTests(unittest.TestCase):
    """The owner's V2 implementation hold must stay visible and consistent until the owner lifts it.

    These tests protect the wording, not the decision: lifting the hold is an owner edit of the ROADMAP section
    (and of these expectations in the same reviewed change).
    """

    def text(self, *parts):
        return g.read(os.path.join(ROOT, *parts))

    def test_hold_is_declared_for_agents_and_in_the_roadmap(self):
        for doc in (('AGENTS.md',), ('docs', 'ROADMAP.md')):
            t = self.text(*doc)
            self.assertIn('V2 IMPLEMENTATION HOLD', t, doc)
            self.assertIn('explicitly', t, doc)

    def test_acceptance_of_an_adr_is_not_authorisation(self):
        roadmap = self.text('docs', 'ROADMAP.md')
        self.assertIn('Accepting an ADR is not authorisation to implement', roadmap)
        self.assertIn('Acceptance is not authorisation', self.text('docs', 'V2-DECISIONS.md'))

    def test_the_management_device_is_the_first_condition_to_lift_the_hold(self):
        # The owner decision of 2026-12-25 replaced the "dedicated smartphone" with the ZenPad: the condition (qualification of the
        # device for its V1 display role) and the hold itself are unchanged.
        roadmap = self.text('docs', 'ROADMAP.md')
        self.assertRegex(roadmap, r'management device \(the ASUS ZenPad P01Z, the first mandatory hardware dependency')
        self.assertIn('owner explicitly approves commencement', roadmap)
        self.assertIn('V2 IMPLEMENTATION HOLD IS IN FORCE', roadmap)

    def test_no_document_says_v2_implementation_can_start_now(self):
        import glob
        import re
        banned = re.compile(r'can start now|may now start|V1 may start|can proceed immediately|Ready to begin|ready to start implement', re.I)
        paths = glob.glob(os.path.join(ROOT, 'docs', '**', '*.md'), recursive=True) + [os.path.join(ROOT, 'AGENTS.md')]
        for path in paths:
            self.assertIsNone(banned.search(g.read(path)), path)

    def test_release_and_recovery_strategy_exists_and_claims_nothing_was_done(self):
        t = self.text('docs', 'RELEASE-AND-RECOVERY.md')
        self.assertIn('**Not created**', t)
        self.assertIn('NOT RUN', t)
        self.assertIn('RELEASE-AND-RECOVERY.md', self.text('docs', 'ROADMAP.md'))


if __name__ == '__main__':
    unittest.main()
