"""Traceability: every scenario in features/cue.feature names tests that exist."""
import importlib
import os
import re
import unittest

FEATURE = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'features', 'cue.feature')


def scenarios():
    tags, out = [], []
    with open(FEATURE, encoding='utf-8') as f:
        lines = f.read().splitlines()
    for line in lines:
        line = line.strip()
        if line.startswith('@'):
            tags += [t[len('@test:'):] for t in line.split() if t.startswith('@test:')]
        elif line.startswith('Scenario:'):
            out.append((line, tags))
            tags = []
    return out


def resolve(dotted):
    module, cls, method = dotted.rsplit('.', 2)
    return getattr(getattr(importlib.import_module(module), cls), method, None)


class FeatureTraceabilityTests(unittest.TestCase):
    def test_every_scenario_is_backed_by_existing_tests(self):
        found = scenarios()
        self.assertGreater(len(found), 30)
        for name, tags in found:
            self.assertTrue(tags, f'{name} has no @test tag')
            for t in tags:
                fn = resolve(t)
                self.assertTrue(callable(fn), f'{name}: {t} does not exist')


if __name__ == '__main__':
    unittest.main()
