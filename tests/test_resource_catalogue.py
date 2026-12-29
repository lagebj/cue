"""The shipped creative resource catalogue (resources/catalogue/*.yaml): strict structure, honesty and completeness invariants (ADR 0045).
It reads only the tracked YAML; no third-party payload exists anywhere in the repository and nothing is fetched."""
import copy
import os
import re
import unittest

from cue.resources import catalogue as C

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


class ShippedCatalogueTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.cat = C.load()
        cls.doc = C.assemble()

    def test_it_loads_and_validates_with_no_problems(self):
        self.assertEqual(C.validate(self.doc), [])

    def test_every_package_and_every_source_is_mapped_by_the_completeness_report(self):
        mapped = {(r['kind'], r['id']) for r in self.cat.completeness}
        for pid in self.cat.packages:
            self.assertIn(('package', pid), mapped, pid)
        for sid in self.cat.sources:
            self.assertIn(('source', sid), mapped, sid)
        for eid in self.cat.engines:
            self.assertIn(('engine', eid), mapped)
        for pid in self.cat.profiles:
            self.assertIn(('profile', pid), mapped)

    def test_the_counts_come_from_the_data_and_are_consistent(self):
        c = C.counts(self.cat)
        self.assertEqual(c['packages'], len(self.cat.packages))
        self.assertEqual(c['sources'], sum(len(p['sources']) for p in self.cat.packages.values()))
        self.assertEqual(c['direct_acquisition_packages'] + c['operator_assisted_packages'] + c['manual_acquisition_packages'] + c['unresolved_packages'], c['packages'])
        self.assertEqual(c['licence_verified_for_exact_artifact'], 0)               # nothing was acquired: no licence is verified
        self.assertEqual(c['completeness_by_kind']['package'], c['packages'])
        self.assertEqual(c['completeness_by_kind']['source'], c['sources'])
        self.assertEqual(c['creative_profiles'], 11)

    def test_every_owner_named_product_family_is_present(self):
        names = ' '.join(p['display_name'].lower() + ' ' + ' '.join(u.lower() for u in p['upstream_names']) for p in self.cat.packages.values())
        for needle in ('string cyborgs', 'caveman cosmonaut', 'cowsynth', 'scarypiano', 'osiris', 'salamander', 'upright', 'cello', 'meatbass', 'war tuba', 'bear sax',
                       'vsco', 'vcsl', 'harmonium', 'tubular', 'pipe organ', 'etherealwinds', 'horse pulse', 'gogodze', 'big rusty', 'swirly', 'percussa', 'dark engine',
                       'digital malfunctions', 'hell drones', 'felt', 'choir of the fallen', 'winter voices', 'beyond the strings', 'some voices', 'flugelhorn', 'warehouse'):
            self.assertIn(needle, names, needle)

    def test_a_genuine_muted_trumpet_is_its_own_source_and_distinct_from_open_brass(self):
        ids = {s for s in self.cat.sources if 'trumpet' in s}
        self.assertTrue({'sgossner.vsco2-ce.open-trumpet', 'sgossner.vsco2-ce.harmon-trumpet', 'sgossner.vsco2-ce.straight-mute-trumpet'} <= ids)
        self.assertIn('muted', self.cat.sources['sgossner.vsco2-ce.harmon-trumpet']['display_name'].lower())

    def test_display_names_explain_the_sound_and_originals_stay_as_aliases(self):
        for sid, s in self.cat.sources.items():
            self.assertNotIn(s['display_name'], s['upstream_names'], sid)
            self.assertNotIn('brønn', s['display_name'].lower(), sid)                  # no band name as an application label
            self.assertFalse(re.search(r'\.(sfz|wav|sf2|dspreset)\b', s['display_name'], re.I), sid)

    def test_no_engine_is_selected_and_nothing_is_marked_verified_or_unattended_without_a_url(self):
        for p in self.cat.packages.values():
            self.assertIsNone(p['engine']['selected'])
            a = p['acquisition']
            self.assertEqual(a['unattended'], a['route'] in C.DIRECT_ROUTES)
            if a['unattended']:
                self.assertTrue(a['artifact_url'].startswith('https://'))
            self.assertIsNone(a['expected_digest'])                                   # no publisher digest is invented
            self.assertFalse(p['licence']['verified_for_exact_artifact'])
        for e in self.cat.engines.values():
            self.assertNotEqual(e['status'], 'selected')

    def test_unknown_facts_stay_explicit_and_proposed_defaults_are_labelled(self):
        unknown = sum(1 for s in self.cat.sources.values() for v in s['capabilities'].values() if v == C.UNKNOWN)
        self.assertGreater(unknown, 0)
        for s in self.cat.sources.values():
            if s['defaults'] is not None:
                self.assertEqual(s['defaults']['status'], 'proposal')

    def test_profiles_are_versioned_recipes_without_a_fixed_key_or_tempo(self):
        for p in self.cat.profiles.values():
            self.assertEqual(p['version'], 1)
            self.assertTrue(p['proposed_sources'])
            self.assertEqual(p['parameters']['status'], 'proposal')
            self.assertNotRegex(str(p['parameters']).lower(), r"'(key|bpm|tempo)'")

    def test_the_validator_rejects_dishonest_entries(self):
        def broken(mutate):
            d = copy.deepcopy(self.doc)
            mutate(d)
            return C.validate(d)
        self.assertTrue(broken(lambda d: d['packages'][0]['licence'].update(verified_for_exact_artifact=True)))
        self.assertTrue(broken(lambda d: d['packages'][0]['engine'].update(selected='sfizz')))
        self.assertTrue(broken(lambda d: d['packages'][0]['acquisition'].update(artifact_url='https://x.example/a.zip?token=abc', route='official_direct_archive', unattended=True)))
        self.assertTrue(broken(lambda d: d['packages'][0]['acquisition'].update(route='manual_acquisition', unattended=True)))
        self.assertTrue(broken(lambda d: d['packages'][0]['acquisition'].update(expected_digest='abc')))
        self.assertTrue(broken(lambda d: d['packages'][0]['sources'][0].update(display_name=d['packages'][0]['sources'][0]['upstream_names'][0])))
        self.assertTrue(broken(lambda d: d['packages'][0]['sources'][0]['capabilities'].pop('loop')))
        self.assertTrue(broken(lambda d: d['completeness'].append({'section': 'x', 'name': 'ghost', 'kind': 'package', 'id': 'nope', 'note': None})))
        self.assertTrue(broken(lambda d: d['profiles'][0]['parameters'].update(key='C Major')))

    def test_the_repository_holds_no_third_party_payload(self):
        for base, dirs, names in os.walk(os.path.join(ROOT, 'resources')):
            for n in names:
                self.assertTrue(n.endswith('.yaml'), n)
                self.assertLess(os.path.getsize(os.path.join(base, n)), 2_000_000)


if __name__ == '__main__':
    unittest.main()
