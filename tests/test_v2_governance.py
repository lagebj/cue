"""Governance lifecycle tests on temporary fixture trees (the real proposals are never modified)."""
import os
import shutil
import tempfile
import textwrap
import unittest

from tests import gherkin, v2_governance as g

SPEC = textwrap.dedent('''\
    # Spec
    ## 6. Performance
    | ID | Requirement |
    |---|---|
    | SP-01 | placement |
    | AI-01 | local |
    | A01 | Existing ordering | Regression |
    | A02 | Import | Regression |
    ''')
INV = textwrap.dedent('''\
    # Investigations
    | ID | Question | Class |
    |---|---|---|
    | I01 | software thing | software |
    | I02 | hardware thing | hardware |
    ''')
ADR = '# ADR {n}: {t}\n\nStatus: {s}\n{extra}\nProposal reference: P{n}.\n\nBody.\n'
REGISTER = textwrap.dedent('''\
    # Register
    | Proposal | Question | ADR | Status | Contract gate | Technology gate |
    |---|---|---|---|---|---|
    {rows}
    ''')
ROADMAP = textwrap.dedent('''\
    # Roadmap
    | ID | Milestone | Depends on | Contract ADRs | Gating investigations | Hardware to progress |
    |---|---|---|---|---|---|
    | V1 | Base | none | 0001 | I01 | None |
    | V2 | Next | V1 | 0002 | none | None |
    ''')
FEATURE = textwrap.dedent('''\
    Feature: F

      @status:implemented @spec:A01 @test:tests.test_v2_governance.Helper.test_ok
      Scenario: implemented
        Given a

      @status:proposed @spec:A02 @decision:0002
      Scenario: proposed
        Given a
    ''')


class Helper:
    def test_ok(self):  # target of the @test tag above
        pass


class Tree:
    def __init__(self):
        self.root = tempfile.mkdtemp()
        self.addcleanup = None

    def write(self, rel, text):
        p = os.path.join(self.root, rel)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, 'w', encoding='utf-8') as f:
            f.write(text)

    def adr(self, n, status, title='Decide', extra=''):
        self.write(f'docs/adr/{n}-{title.lower()}.md', ADR.format(n=n, t=title, s=status, extra=extra))

    def register(self, rows):
        self.write('docs/V2-DECISIONS.md', REGISTER.format(rows='\n'.join(
            f'| P{n} | q | [{n}](adr/{n}-decide.md) | {s} | {gate} | |' for n, s, gate in rows)))


class GovernanceBase(unittest.TestCase):
    def setUp(self):
        self.t = Tree()
        self.addCleanup(shutil.rmtree, self.t.root, True)
        self.t.write('docs/specs/creative-performance-appliance.md', SPEC)
        self.t.write('docs/INVESTIGATIONS.md', INV)
        self.t.adr('0001', 'Accepted (M1)')
        self.t.adr('0002', 'Proposed')
        self.t.register([('0001', 'Accepted', 'owner decision'), ('0002', 'Proposed', 'I01')])
        self.t.write('docs/ROADMAP.md', ROADMAP)
        self.t.write('features/v2/a.feature', FEATURE)

    def problems(self, scenarios=True):
        p = g.check_adrs(self.t.root) + g.check_register(self.t.root) + g.check_roadmap(self.t.root)
        return p + g.check_scenarios(self.t.root) if scenarios else p


class BaselineTests(GovernanceBase):
    def test_fixture_is_clean(self):
        self.assertEqual(self.problems(), [])


class AdrLifecycleTests(GovernanceBase):
    def test_accepting_an_adr_with_legitimate_scenario_promotion_is_valid(self):
        self.t.adr('0002', 'Accepted')
        self.t.register([('0001', 'Accepted', 'x'), ('0002', 'Accepted', 'I01')])
        # scenario still waiting on the now-resolved decision is flagged ...
        self.assertTrue(any('resolve the scenario' in p for p in self.problems()))
        # ... and promoting it (same PR) is clean
        self.t.write('features/v2/a.feature', FEATURE.replace('@status:proposed @spec:A02 @decision:0002',
                                                               '@status:planned @spec:A02 @adr:0002'))
        self.assertEqual(self.problems(), [])

    def test_adding_a_new_adr_needs_no_other_change(self):
        self.t.adr('0003', 'Proposed')
        self.t.write('docs/V2-DECISIONS.md', g.read(os.path.join(self.t.root, 'docs/V2-DECISIONS.md')) +
                     '| P0003 | q | [0003](adr/0003-decide.md) | Proposed | I01 | |\n')
        self.assertEqual(self.problems(), [])

    def test_a_proposal_missing_from_the_register_is_detected(self):
        self.t.adr('0003', 'Proposed')
        self.assertTrue(any('missing from docs/V2-DECISIONS.md' in p for p in self.problems()))

    def test_rejected_and_deprecated_are_recognised_statuses(self):
        for s in ('Rejected', 'Deprecated'):
            self.t.adr('0002', s)
            self.t.register([('0001', 'Accepted', 'x'), ('0002', s, 'I01')])
            self.t.write('features/v2/a.feature', FEATURE.split('  @status:proposed')[0].replace('@spec:A01', '@spec:A01 @spec:A02'))
            self.assertEqual(self.problems(), [], s)

    def test_unknown_status_is_rejected(self):
        self.t.adr('0002', 'Maybe')
        self.assertTrue(any('unrecognised or missing Status' in p for p in self.problems()))

    def test_register_status_conflicting_with_the_adr_is_detected(self):
        self.t.register([('0001', 'Accepted', 'x'), ('0002', 'Accepted', 'I01')])
        self.assertTrue(any("listed as 'accepted'" in p for p in self.problems()))

    def test_invalid_adr_references_are_detected(self):
        self.t.adr('0002', 'Proposed', extra='Depends on: ADR 0099\n')
        self.assertTrue(any('ADR 0099, which does not exist' in p for p in self.problems()))

    def test_accepted_adr_cannot_depend_on_an_unaccepted_one(self):
        self.t.adr('0001', 'Accepted', extra='Depends on: ADR 0002\n')
        self.assertTrue(any('Accepted but depends on ADR 0002' in p for p in self.problems()))

    def test_heading_number_must_match_filename(self):
        p = os.path.join(self.t.root, 'docs/adr/0002-decide.md')
        with open(p, 'w') as f:
            f.write('# ADR 0007: x\n\nStatus: Proposed\n')
        self.assertTrue(any('heading must be' in x for x in self.problems()))


class SupersessionTests(GovernanceBase):
    def test_valid_bidirectional_supersession(self):
        self.t.adr('0001', 'Superseded by ADR 0003')
        self.t.adr('0003', 'Accepted', extra='Supersedes: ADR 0001\n')
        self.t.register([('0001', 'Superseded', 'x'), ('0002', 'Proposed', 'I01'), ('0003', 'Accepted', 'x')])
        self.assertEqual(self.problems(), [])

    def test_one_directional_supersession_is_detected(self):
        self.t.adr('0003', 'Accepted', extra='Supersedes: ADR 0001\n')
        self.t.register([('0001', 'Accepted', 'x'), ('0002', 'Proposed', 'I01'), ('0003', 'Accepted', 'x')])
        self.assertTrue(any('must be Superseded by ADR 0003' in p for p in self.problems()))

    def test_superseded_must_name_a_real_superseding_adr(self):
        self.t.adr('0001', 'Superseded')
        self.t.register([('0001', 'Superseded', 'x'), ('0002', 'Proposed', 'I01')])
        self.assertTrue(any('without naming' in p for p in self.problems()))

    def test_superseded_by_adr_without_the_reverse_link_is_detected(self):
        self.t.adr('0001', 'Superseded by ADR 0002')
        self.t.register([('0001', 'Superseded', 'x'), ('0002', 'Proposed', 'I01')])
        self.assertTrue(any('has no "Supersedes: ADR 0001"' in p for p in self.problems()))


class ScenarioLifecycleTests(GovernanceBase):
    def feature(self, body):
        self.t.write('features/v2/a.feature', 'Feature: F\n\n' + textwrap.dedent(body))

    def test_implemented_scenario_cannot_rest_on_an_unresolved_decision(self):
        self.feature('''\
              @status:implemented @spec:A01 @spec:A02 @adr:0002 @test:tests.test_v2_governance.Helper.test_ok
              Scenario: x
                Given a
            ''')
        self.assertTrue(any('governed by ADR 0002 which is proposed' in p for p in self.problems()))
        self.t.adr('0002', 'Accepted')
        self.t.register([('0001', 'Accepted', 'x'), ('0002', 'Accepted', 'I01')])
        self.assertEqual(self.problems(), [])

    def test_implemented_without_an_existing_test_is_rejected(self):
        self.feature('''\
              @status:implemented @spec:A01 @spec:A02 @test:tests.nope.Nope.test_nope
              Scenario: x
                Given a
            ''')
        self.assertTrue(any('does not exist' in p for p in self.problems()))

    def test_planned_hardware_and_experimental_never_claim_tests(self):
        for st in ('planned', 'hardware', 'experimental'):
            self.feature(f'''\
                  @status:{st} @spec:A01 @spec:A02 @test:tests.test_v2_governance.Helper.test_ok
                  Scenario: x
                    Given a
                ''')
            self.assertTrue(any('must not claim @test' in p for p in self.problems()), st)

    def test_proposed_needs_an_unresolved_decision(self):
        self.feature('''\
              @status:proposed @spec:A01 @spec:A02
              Scenario: x
                Given a
            ''')
        self.assertTrue(any('must name the unresolved @decision' in p for p in self.problems()))

    def test_planned_scenarios_cannot_hide_a_disputed_decision(self):
        self.feature('''\
              @status:planned @spec:A01 @spec:A02 @decision:0002
              Scenario: x
                Given a
            ''')
        self.assertTrue(any('only proposed scenarios may carry @decision' in p for p in self.problems()))

    def test_hardware_scenario_cannot_be_satisfied_by_a_test(self):
        self.feature('''\
              @status:hardware @spec:A01 @spec:A02 @test:tests.test_v2_governance.Helper.test_ok
              Scenario: x
                Given a
            ''')
        self.assertTrue(self.problems())

    def test_requires_hardware_is_an_independent_dimension_on_implemented_scenarios(self):
        self.feature('''\
              @status:implemented @requires-hardware @spec:A01 @spec:A02 @test:tests.test_v2_governance.Helper.test_ok
              Scenario: x
                Given a
            ''')
        self.assertEqual(self.problems(), [])

    def test_unknown_tag_unknown_status_and_missing_acceptance_row_are_detected(self):
        self.feature('''\
              @status:done @spec:A01 @bogus
              Scenario: x
                Given a
            ''')
        p = '\n'.join(self.problems())
        self.assertIn('unknown tag @bogus', p)
        self.assertIn('exactly one @status', p)
        self.assertIn('acceptance row A02 has no scenario', p)

    def test_a_removed_adr_is_a_reference_error(self):
        os.remove(os.path.join(self.t.root, 'docs/adr/0002-decide.md'))
        self.assertTrue(any('ADR 0002, which does not exist' in p for p in self.problems()))


class RoadmapGateTests(GovernanceBase):
    def test_hardware_investigation_cannot_gate_a_contract_or_a_hardware_free_milestone(self):
        self.t.register([('0001', 'Accepted', 'x'), ('0002', 'Proposed', 'I02')])
        self.assertTrue(any('needs hardware' in p for p in self.problems()))
        self.t.write('docs/ROADMAP.md', ROADMAP.replace('| I01 |', '| I02 |'))
        self.assertTrue(any('gates on hardware investigation I02' in p for p in self.problems()))

    def test_unknown_dependency_and_cycles_are_detected(self):
        self.t.write('docs/ROADMAP.md', ROADMAP.replace('| none | 0001', '| V2 | 0001').replace('| V1 | 0002', '| V9 | 0002'))
        p = '\n'.join(self.problems())
        self.assertIn('unknown milestone V9', p)


class AdrDependencyGraphTests(GovernanceBase):
    """Normative acceptance dependencies are acyclic and name live ADRs; legal and illegal acceptance orders (fixtures only)."""

    def graph(self, deps):
        for n, d in deps.items():
            self.t.adr(n, 'Proposed', extra=('Depends on: ' + ', '.join('ADR ' + x for x in d) + '\n') if d else '')
        self.t.register([('0001', 'Accepted', 'x')] + [(n, 'Proposed', 'I01') for n in deps if n != '0001'])

    def test_a_mutual_dependency_is_a_cycle_and_is_detected(self):
        self.graph({'0002': ['0003'], '0003': ['0002']})
        self.assertTrue(any('ADR dependency cycle: 0002 -> 0003 -> 0002' in p for p in self.problems(scenarios=False)))

    def test_a_longer_cycle_and_a_self_dependency_are_detected(self):
        self.graph({'0002': ['0003'], '0003': ['0004'], '0004': ['0002']})
        self.assertTrue(any('ADR dependency cycle' in p for p in self.problems(scenarios=False)))
        self.graph({'0002': ['0002'], '0003': [], '0004': []})
        self.assertTrue(any('depends on itself' in p for p in self.problems(scenarios=False)))

    def test_a_chain_and_a_diamond_are_valid(self):
        self.graph({'0002': ['0003', '0004'], '0003': ['0005'], '0004': ['0005'], '0005': ['0001']})
        self.assertEqual([p for p in self.problems(scenarios=False) if 'cycle' in p], [])
        self.assertIsNone(g.adr_cycle({'a': ['b', 'c'], 'b': ['d'], 'c': ['d'], 'd': []}))

    def test_a_dependency_must_be_accepted_before_its_dependant_and_acceptance_in_the_right_order_is_valid(self):
        self.graph({'0002': ['0003'], '0003': ['0001']})
        self.t.adr('0002', 'Accepted', extra='Depends on: ADR 0003\n')
        self.t.register([('0001', 'Accepted', 'x'), ('0002', 'Accepted', 'I01'), ('0003', 'Proposed', 'I01')])
        self.assertTrue(any('Accepted but depends on ADR 0003' in p for p in self.problems(scenarios=False)))
        self.t.adr('0003', 'Accepted', extra='Depends on: ADR 0001\n')
        self.t.register([('0001', 'Accepted', 'x'), ('0002', 'Accepted', 'I01'), ('0003', 'Accepted', 'I01')])
        self.assertEqual(self.problems(scenarios=False), [])

    def test_a_live_adr_cannot_depend_on_a_rejected_one(self):
        self.graph({'0002': ['0003'], '0003': []})
        self.t.adr('0003', 'Rejected')
        self.t.register([('0001', 'Accepted', 'x'), ('0002', 'Proposed', 'I01'), ('0003', 'Rejected', 'I01')])
        self.assertTrue(any('depends on ADR 0003, which is rejected' in p for p in self.problems(scenarios=False)))


class PendingOperationRowTests(GovernanceBase):
    """The controller-admission exemption is tied to a recognised ADR, a valid lifecycle state and an implementing milestone."""

    def setUp(self):
        super().setUp()
        self.t.write('docs/ROADMAP.md', ROADMAP.replace('| V2 | Next | V1 | 0002 |', '| V2 | Next | V1 | 0002 0003 |'))

    def exempt(self, cell, represented=False):
        return g.matrix_exemption(self.t.root, cell, represented)

    def test_a_proposed_adr_with_an_implementing_milestone_exempts_its_row(self):
        self.assertEqual(self.exempt('Enter *(proposed, ADR 0002)*'), (True, None))

    def test_arbitrary_proposal_wording_exempts_nothing(self):
        for cell in ('Enter *(proposed)*', 'Enter *(proposed, someday)*', 'Enter *(accepted)*', 'Enter *(proposed ADR 0002)*'):
            exempt, problem = self.exempt(cell)
            self.assertFalse(exempt, cell)
            self.assertIn('malformed pending marker', problem, cell)

    def test_an_unmarked_row_is_never_exempt_and_never_a_problem(self):
        self.assertEqual(self.exempt('Plain operation'), (False, None))

    def test_the_marker_must_name_an_existing_adr(self):
        self.assertIn('missing ADR 0099', self.exempt('Enter *(proposed, ADR 0099)*')[1])

    def test_the_marker_must_match_the_lifecycle_state_of_the_adr(self):
        exempt, problem = self.exempt('Enter *(accepted, not implemented, ADR 0002)*')
        self.assertFalse(exempt)
        self.assertIn('ADR 0002 is proposed', problem)
        self.t.adr('0002', 'Accepted')
        self.assertEqual(self.exempt('Enter *(accepted, not implemented, ADR 0002)*'), (True, None))
        self.assertIn('is accepted', self.exempt('Enter *(proposed, ADR 0002)*')[1])

    def test_a_rejected_adr_no_longer_exempts_its_row(self):
        self.t.adr('0002', 'Rejected')
        exempt, problem = self.exempt('Enter *(proposed, ADR 0002)*')
        self.assertFalse(exempt)
        self.assertIn('is rejected', problem)

    def test_an_adr_without_an_implementing_milestone_exempts_nothing(self):
        self.t.write('docs/ROADMAP.md', ROADMAP.replace('| V2 | Next | V1 | 0002 |', '| V2 | Next | V1 | 0001 |'))
        self.assertIn('no implementing milestone or sub-wave', self.exempt('Enter *(proposed, ADR 0002)*')[1])

    def test_a_sub_wave_that_names_the_adr_is_a_valid_implementing_point(self):
        self.t.write('docs/ROADMAP.md', ROADMAP.replace('| V2 | Next | V1 | 0002 |', '| V2 | Next | V1 | 0001 |') + '\n| Sub-wave | Kind | Scope | Depends on | Experiment class |\n|---|---|---|---|---|\n'
                     '| V2T | Timing extension | x | The contract deliverable of V2; ADR 0002 Accepted | Fixture-based |\n')
        self.assertEqual(g.implementing_waves(self.t.root, '0002'), ['V2T'])

    def test_a_row_that_is_implemented_must_drop_its_marker(self):
        exempt, problem = self.exempt('Enter *(proposed, ADR 0002)*', represented=True)
        self.assertFalse(exempt)
        self.assertIn('remove the pending marker', problem)


class SubWaveGraphTests(GovernanceBase):
    """Sub-waves depend on named deliverables, software-only experiments wait for nothing, appliance experiments follow V6T0."""

    TABLE = (ROADMAP + '\n| Sub-wave | Kind | Scope | Depends on (named deliverables) | Experiment class |\n|---|---|---|---|---|\n' +
             '{rows}\n')

    def rows(self, *rows):
        self.t.write('docs/ROADMAP.md', self.TABLE.format(rows='\n'.join(rows)))
        return g.check_roadmap(self.t.root)

    def test_a_valid_set_has_no_problem(self):
        self.assertEqual(self.rows('| V2T | e | s | The contract deliverable of V2 | Fixture-based |',
                                   '| V2T1 | e | s | Nothing | Software-only |'), [])

    def test_a_sub_wave_cannot_wait_for_its_whole_parent_wave(self):
        self.assertTrue(any('bare V2' in p for p in self.rows('| V2T | e | s | V2 | Fixture-based |')))

    def test_a_software_only_experiment_waits_for_nothing(self):
        self.assertTrue(any('software-only experiment' in p for p in self.rows(
            '| V2T | e | s | Nothing | Fixture-based |', '| V2T1 | e | s | V2T | Software-only |')))

    def test_a_cycle_and_an_unknown_dependency_are_detected(self):
        problems = self.rows('| V2T | e | s | V2T1 | Fixture-based |', '| V2T1 | e | s | V2T | Fixture-based |')
        self.assertTrue(any('sub-wave cycle' in p for p in problems))
        self.assertTrue(any('unknown sub-wave V2T9' in p for p in self.rows('| V2T | e | s | V2T9 | Fixture-based |')))

    def test_an_appliance_experiment_needs_the_minimum_safeguards_first(self):
        base = ['| V2T0 | e | s | The deliverable of V2 | Fixture-based |']
        self.assertTrue(any('not preceded by the minimum safeguards' in p for p in self.rows(
            *base, '| V2T3 | e | s | Nothing | Appliance |', '| V6T0 | e | s | The deliverable of V6 | Fixture-based |')))


class GherkinParserTests(unittest.TestCase):
    TEXT = textwrap.dedent('''\
        @feature-tag
        Feature: F
          Background:
            Given something
          @a
          Scenario: one
            Given x
          @b @c
          Scenario Outline: two <v>
            Given <v>
            Examples:
              | v |
              | 1 |
              | 2 |
          Example: three
            Given y
            """
            Scenario: inside a doc string is not a scenario
            """
          Rule: R
            @d
            Scenario Template: four
              Given <v>
              Examples:
                | v |
                | 3 |
        ''')

    def test_all_constructs_are_found(self):
        s = gherkin.parse(self.TEXT)
        self.assertEqual([x.name for x in s], ['one', 'two <v>', 'three', 'four'])
        self.assertEqual(s[1].example_rows, 2)
        self.assertIn('@feature-tag', s[0].tags)

    def test_outline_without_examples_is_an_error(self):
        with self.assertRaises(gherkin.GherkinError):
            gherkin.parse('Feature: F\n  Scenario Outline: x\n    Given <v>\n')

    def test_misspelt_scenario_keyword_is_an_error_not_an_omission(self):
        with self.assertRaises(gherkin.GherkinError):
            gherkin.parse('Feature: F\n  Scenarios: x\n  Scenarion: y\n    Given a\n')

    def test_existing_feature_files_parse_and_none_is_omitted(self):
        root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        text = g.read(os.path.join(root, 'features', 'cue.feature'))
        import re
        self.assertEqual(len(gherkin.parse(text)), len(re.findall(r'(?m)^\s*Scenario:', text)))


if __name__ == '__main__':
    unittest.main()
