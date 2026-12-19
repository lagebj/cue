"""Traceability for the V2 behavioural scenarios in features/v2.

Documentation contract only: it does not execute scenarios. It keeps planned, proposed, experimental and
hardware scenarios from being mistaken for implemented behaviour, and links scenarios to the specification
and to Proposed ADRs.
"""
import glob
import os
import re
import unittest

from tests.test_features import resolve

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SPEC = os.path.join(ROOT, 'docs', 'specs', 'creative-performance-appliance.md')
STATUSES = {'implemented', 'planned', 'proposed', 'experimental', 'hardware'}


def read(path):
    with open(path, encoding='utf-8') as f:
        return f.read()


def v2_scenarios():
    out = []
    for path in sorted(glob.glob(os.path.join(ROOT, 'features', 'v2', '*.feature'))):
        tags = []
        for line in read(path).splitlines():
            line = line.strip()
            if line.startswith('@'):
                tags += line.split()
            elif line.startswith('Scenario:'):
                out.append((os.path.basename(path), line, tags))
                tags = []
    return out


def tagged(tags, prefix):
    return [t[len(prefix):] for t in tags if t.startswith(prefix)]


class V2FeatureTraceabilityTests(unittest.TestCase):
    def setUp(self):
        self.scenarios = v2_scenarios()
        self.spec = read(SPEC)

    def test_scenarios_exist(self):
        self.assertGreater(len(self.scenarios), 40)

    def test_exactly_one_known_status_per_scenario(self):
        for f, name, tags in self.scenarios:
            st = tagged(tags, '@status:')
            self.assertEqual(len(st), 1, f'{f}: {name}')
            self.assertIn(st[0], STATUSES, f'{f}: {name}')

    def test_only_implemented_scenarios_name_tests_and_they_exist(self):
        for f, name, tags in self.scenarios:
            tests = tagged(tags, '@test:')
            if tagged(tags, '@status:') == ['implemented']:
                self.assertTrue(tests, f'{f}: {name} is implemented without a test')
                for t in tests:
                    self.assertTrue(callable(resolve(t)), f'{f}: {name}: {t} does not exist')
            else:
                self.assertFalse(tests, f'{f}: {name} claims tests but is not implemented')

    def test_every_scenario_links_to_the_specification(self):
        for f, name, tags in self.scenarios:
            specs = tagged(tags, '@spec:')
            self.assertTrue(specs, f'{f}: {name} has no @spec tag')
            for s in specs:
                if re.fullmatch(r'A\d\d', s):
                    self.assertRegex(self.spec, rf'\| {s} \|', f'{name}: {s}')
                elif re.fullmatch(r'(SP|AI)-\d\d', s):
                    self.assertIn(f'| {s} |', self.spec, f'{name}: {s}')
                elif s.startswith('§'):
                    self.assertTrue(re.search(rf'^#+ {re.escape(s[1:])}\b', self.spec, re.M), f'{name}: {s}')
                elif re.fullmatch(r'ADR\d{4}', s):
                    self.assertTrue(glob.glob(os.path.join(ROOT, 'docs', 'adr', s[3:] + '-*.md')), f'{name}: {s}')
                else:
                    self.fail(f'{name}: unknown @spec {s}')

    def test_decision_tags_name_proposed_adrs(self):
        for f, name, tags in self.scenarios:
            for d in tagged(tags, '@decision:'):
                found = glob.glob(os.path.join(ROOT, 'docs', 'adr', d + '-*.md'))
                self.assertEqual(len(found), 1, f'{name}: ADR {d}')
                self.assertRegex(read(found[0]), r'(?m)^Status: Proposed', f'{name}: ADR {d} is not Proposed')

    def test_every_acceptance_row_has_a_scenario(self):
        rows = set(re.findall(r'(?m)^\| (A\d\d) \|', self.spec))
        covered = {s for _, _, tags in self.scenarios for s in tagged(tags, '@spec:')}
        self.assertEqual(sorted(rows - covered), [])

    def test_proposed_adrs_are_marked_proposed(self):
        paths = [p for p in glob.glob(os.path.join(ROOT, 'docs', 'adr', '*.md'))
                 if int(os.path.basename(p)[:4]) >= 16]
        self.assertEqual(len(paths), 9)
        for path in paths:
            self.assertRegex(read(path), r'(?m)^Status: Proposed', path)


if __name__ == '__main__':
    unittest.main()
