"""Traceability: every scenario in features/cue.feature names tests that exist."""
import importlib
import os
import unittest

from tests import gherkin

FEATURE = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'features', 'cue.feature')


def scenarios():
    """(header, [dotted test names]) for every scenario, including outlines (no scenario is skipped)."""
    return [(f'{s.kind}: {s.name}', s.tagged('@test:')) for s in gherkin.parse_file(FEATURE)]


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
