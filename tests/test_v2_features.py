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


class V2AuthorisationTests(unittest.TestCase):
    """V2 development was authorised by the owner on 2026-12-25 (the former implementation hold is lifted).

    These tests protect the record and the distinctions around it, not the decision: authorisation is not acceptance of an ADR,
    not hardware qualification and not readiness. Changing the authorisation record is an owner decision made through a reviewed change.
    """

    def text(self, *parts):
        return g.read(os.path.join(ROOT, *parts))

    def test_authorisation_is_recorded_for_agents_and_in_the_roadmap(self):
        for doc in (('AGENTS.md',), ('docs', 'ROADMAP.md')):
            t = self.text(*doc)
            self.assertIn('V2 DEVELOPMENT IS AUTHORISED', t, doc)
            self.assertIn('2026-12-25', t, doc)
            self.assertNotIn('HOLD IS IN FORCE', t, doc)
            self.assertNotIn('IMPLEMENTATION HOLD (owner decision, in force)', t, doc)

    def test_the_three_owner_decisions_and_every_readiness_condition_are_recorded(self):
        roadmap = self.text('docs', 'ROADMAP.md')
        for needle in ('Owner decisions recorded on 2026-12-25', '**Management device.**', '**Rollback risk.**',
                       '**Baseline and commencement.**', 'Management device availability',
                       'Management device qualification for commencing development', 'Identified V1 baseline',
                       'Verified configuration backup', 'Accepted rollback risk', 'Explicit owner authorisation'):
            self.assertIn(needle, roadmap, needle)

    def test_the_history_of_the_hold_is_preserved(self):
        roadmap = self.text('docs', 'ROADMAP.md')
        self.assertIn('History: why the hold existed (preserved)', roadmap)
        self.assertIn('PR 11', roadmap)
        self.assertIn('to be preserved intact', roadmap)

    def test_acceptance_of_an_adr_is_not_authorisation_and_authorisation_is_not_acceptance(self):
        roadmap = self.text('docs', 'ROADMAP.md')
        self.assertIn('Accepting an ADR is not authorisation to implement, and authorising development is not accepting an ADR', roadmap)
        self.assertIn('Acceptance is not authorisation, and authorisation is not acceptance', self.text('docs', 'V2-DECISIONS.md'))
        for needle in ('Authorisation to begin development', 'Acceptance of an architectural decision', 'Automated implementation evidence',
                       'Physical hardware qualification', 'Operational readiness', 'Concert readiness'):
            self.assertIn(needle, roadmap, needle)

    def test_authorisation_does_not_claim_readiness_or_qualification(self):
        roadmap = self.text('docs', 'ROADMAP.md')
        self.assertIn('do not** declare the appliance concert-ready', roadmap)
        self.assertIn('do not** mark any unperformed physical test as passed', roadmap)
        self.assertIn('do not** accept any Proposed ADR', roadmap)

    def test_the_physical_qualification_items_stay_identifiable(self):
        # Identifiable, not frozen: an item may move from "open" to qualified once dated physical evidence is recorded
        # (that evidence is judged in review, never inferred from a simulated test). The roadmap keeps naming each item
        # wherever it currently sits, instead of requiring it to stay in an "open" section.
        roadmap = self.text('docs', 'ROADMAP.md')
        self.assertIn('Physical qualification boundaries', roadmap)
        for needle in ('2 to 10 metre', 'legibility', 'Long-term unpowered tablet storage', 'Battery depletion', 'Sleeping-tablet',
                       'foot controller', 'Multichannel audio interface', 'Integrated rehearsal and concert', 'Physical rollback',
                       'deferred Android recovery tests', 'power-button'):
            self.assertIn(needle, roadmap, needle)

    def test_the_v1_protection_guardrails_are_recorded(self):
        roadmap = self.text('docs', 'ROADMAP.md')
        section = roadmap[roadmap.index('V1 protection guardrails'):roadmap.index('Management device and authority')]
        for needle in ('original USB setlist workflow', 'Existing V1 YAML configuration', 'cache behaviour and storage limits',
                       'HID semantics', 'independently of the management device', 'can never interrupt playback', 'fully offline',
                       'incrementally', 'operational dependency of ordinary playback', 'recoverable across upgrades and rollback',
                       'v1-baseline-2026-12-25', 'No permanent V1 maintenance branch'):
            self.assertIn(needle, section, needle)

    def test_the_management_device_is_a_replaceable_peripheral_without_authority(self):
        roadmap = self.text('docs', 'ROADMAP.md')
        self.assertRegex(roadmap, r'ASUS ZenPad P01Z\*\* \(Android 5\.0\.2, API 21, x86\)')
        self.assertIn('replaceable management peripheral, not the owner of application state', roadmap)
        self.assertIn('Android Open Accessory', roadmap)
        self.assertIn('no networking dependency', roadmap)

    def test_the_first_milestone_is_identified_and_its_prerequisite_decisions_are_listed(self):
        roadmap = self.text('docs', 'ROADMAP.md')
        self.assertIn('Confirmed starting point: V1 (domain model and operational contracts)', roadmap)
        self.assertIn('Prerequisite decisions that still need the owner', roadmap)

    def test_no_document_still_declares_the_hold_in_force(self):
        import glob
        import re
        stale = re.compile(r'hold is in force|hold lasts|while the hold|under the (V2 )?(implementation )?hold|subject to the V2 implementation hold', re.I)
        paths = glob.glob(os.path.join(ROOT, 'docs', '**', '*.md'), recursive=True) + glob.glob(os.path.join(ROOT, 'features', '**', '*.feature'), recursive=True) + [os.path.join(ROOT, 'AGENTS.md')]
        for path in paths:
            m = stale.search(g.read(path))
            self.assertIsNone(m, (path, m and m.group(0)))

    def test_release_and_recovery_records_the_baseline_tag_and_keeps_rollback_not_run(self):
        t = self.text('docs', 'RELEASE-AND-RECOVERY.md')
        self.assertIn('v1-baseline-2026-12-25', t)
        self.assertIn('c5f6910', t)
        self.assertIn('NOT RUN', t)
        self.assertIn('No permanent V1 maintenance branch', t)
        self.assertIn('must not be moved or deleted', t)
        self.assertIn('RELEASE-AND-RECOVERY.md', self.text('docs', 'ROADMAP.md'))

    def test_the_adrs_accepted_before_v2_began_stay_on_record_and_later_acceptance_stays_possible(self):
        # Historical: the owner accepted 0016, 0017 and 0018 on 2026-12-20, before the authorisation of 2026-12-25.
        recs, _ = g.adrs(ROOT)
        for num in ('0016', '0017', '0018'):
            self.assertEqual(recs[num]['status'], 'accepted', num)
            self.assertIn('owner, 2026-12-20', recs[num]['status_line'], num)
        # Authorisation is not acceptance, but later reviewed owner decisions may accept any other ADR, so no list of
        # "still Proposed" ADRs is frozen here. The register agreeing with the ADR files is checked structurally by
        # test_decision_register_matches_the_adrs_and_investigation_classes, and an Accepted ADR may depend only on
        # Accepted ADRs (check_adrs).
        self.assertIn('Acceptance is not authorisation, and authorisation is not acceptance', self.text('docs', 'V2-DECISIONS.md'))


class InstrumentLayerAndMusicalContextRefinementTests(unittest.TestCase):
    """Owner-directed refinements of 2026-12-25 (spec 8.5 to 8.7, 10.4, ADR 0033).

    Documentation contract only. Lifecycle-aware: nothing here pins an ADR's status or a scenario's status, so
    accepting ADR 0033 or implementing a scenario later never needs a change to this class.
    """

    def text(self, *parts):
        return g.read(os.path.join(ROOT, *parts))

    def spec(self):
        return self.text('docs', 'specs', 'creative-performance-appliance.md')

    def test_the_new_acceptance_rows_have_scenarios_in_the_new_feature_files(self):
        rows, _ = g.spec_ids(self.spec())
        new_rows = {'A%d' % n for n in range(56, 74)}
        self.assertLessEqual(new_rows, rows)
        covered = set()
        for name in ('instrument-library', 'layer-editing', 'musical-context'):
            path = os.path.join(ROOT, 'features', 'v2', name + '.feature')
            self.assertTrue(os.path.exists(path), name)
            for s in gherkin.parse_file(path):
                covered |= {x for x in s.tagged('@spec:') if x in new_rows}
        self.assertEqual(sorted(new_rows - covered), [])

    def test_instrument_adr_exists_is_registered_and_leaves_technology_undecided(self):
        recs, _ = g.adrs(ROOT)
        self.assertIn('0033', recs)
        self.assertIn('0033', self.text('docs', 'V2-DECISIONS.md'))
        undecided = recs['0033']['text'].split('## Explicitly not decided')[1]
        for word in ('sampler', 'SFZ', 'provisioning transport', 'Synthesiser engine'):
            self.assertIn(word.lower(), undecided.lower())
        spec = self.spec()
        self.assertIn('Neither is an accepted technology decision', spec)
        self.assertIn('not automatically compatible with every SFZ sampler', spec)
        self.assertIn('ARIA or Sforzando', spec)

    def test_investigations_cover_the_new_questions_with_honest_classes(self):
        inv = g.investigations(ROOT)
        classes = {i: inv[i]['class'] for i in ('I18', 'I19', 'I20', 'I21', 'I22')}
        self.assertEqual(classes, {'I18': 'software', 'I19': 'hardware', 'I20': 'software', 'I21': 'software', 'I22': 'software'})

    def test_storage_budgets_are_reconciled_without_a_shared_instrument_and_model_allowance(self):
        spec = self.spec()
        self.assertNotIn('| Models and instruments | 8 |', spec)
        self.assertIn('Target 5–8; initial configurable ceiling 10', spec)
        self.assertIn('| AI models | Separately configurable', spec)
        self.assertIn('74 GiB', spec)
        self.assertIn('never evicted by cache or creative cleanup', spec)
        adr = g.adrs(ROOT)[0]['0020']['text']
        self.assertIn('supersedes the specification', adr)
        self.assertIn('5 to 8 GiB', adr)

    def test_free_only_trumpet_and_gaps_are_recorded_and_nothing_is_bundled_or_downloaded(self):
        spec = self.spec()
        for name in ('Salamander Grand Piano', 'Piano in 162', 'VSCO 2 Community Edition', 'Versilian Community Sample Library',
                     'Karoryfer x bigcat Cello', 'Etherealwinds Harp II', 'Dave Choir', 'Virtual Playing Orchestra'):
            self.assertIn(name, spec)
        self.assertIn('freely available, legitimately licensed assets only', spec)
        self.assertIn('Synthetic brass MUST NOT be substituted silently', spec)
        self.assertIn('felt piano, harmonium, flugelhorn', spec)
        self.assertIn('NEVER download, update or replace instruments', spec)
        self.assertIn('never bundled into Git, the devcontainer or ordinary software releases', spec)
        self.assertIn('Wine', spec)

    def test_layer_editing_is_refused_in_performance_and_never_destroys_or_regenerates_silently(self):
        spec = self.spec()
        self.assertIn('not admitted in PERFORMANCE', spec)
        self.assertIn('No pedal combination is added for instrument editing', spec)
        self.assertIn('Unchanged layers reuse the original rendered audio bytes', spec)
        self.assertIn('Disabling is non-destructive', spec)
        self.assertIn('NEVER requires regenerating approved audio', spec)

    def test_musical_context_never_assumes_a_scale(self):
        spec = self.spec()
        self.assertIn('Detecting a C does not establish C major', spec)
        self.assertIn('MUST NOT silently impose major, minor or any other scale', spec)
        self.assertIn('A scale is an optional constraint', spec)
        self.assertIn('Songs are not required to declare a scale or key', spec)

    def test_roadmap_places_the_work_inside_the_existing_dependency_model(self):
        ms = g.milestones(ROOT)
        v8 = ms['V8']
        self.assertIn('0033', v8['contract adrs'])
        for hw in ('I19',):
            self.assertNotIn(hw, v8['gating investigations'])
        self.assertIn('no instrument library, renderer, layer editing or creative UI', ms['V1']['scope / exclusions'])
        self.assertNotIn('V10', g.closure(ms, 'V8'))
        self.assertNotIn('V9', g.closure(ms, 'V8'))



class SynthesisAndAtmosphericPaletteRefinementTests(unittest.TestCase):
    """Second owner-directed refinement of 2026-12-25 (spec 8.8). Documentation contract only and lifecycle-aware."""

    def spec(self):
        return g.read(os.path.join(ROOT, 'docs', 'specs', 'creative-performance-appliance.md'))

    def test_synthesis_rows_have_scenarios(self):
        rows, reqs = g.spec_ids(self.spec())
        new_rows = {'A%d' % n for n in range(74, 82)}
        self.assertLessEqual(new_rows, rows)
        self.assertIn('AI-14', reqs)
        covered = set()
        path = os.path.join(ROOT, 'features', 'v2', 'synthesis-palette.feature')
        for s in gherkin.parse_file(path):
            covered |= set(s.tagged('@spec:'))
        self.assertEqual(sorted((new_rows | {'AI-14'}) - covered), [])

    def test_no_engine_is_committed_and_candidates_and_criteria_are_recorded(self):
        spec = self.spec()
        for word in ('Surge XT', 'Yoshimi', 'Cardinal', 'surgepy', 'none is selected', 'One versatile, qualified engine is preferred'):
            self.assertIn(word, spec)
        for criterion in ('fully offline operation', 'headless audio rendering', 'stereo rendering', 'programmatic preset and parameter control',
                          'factory preset and wavetable availability', 'commercial use of rendered audio', 'version pinning',
                          'engine failure isolation', 'installation and recovery'):
            self.assertIn(criterion, spec)
        recs, _ = g.adrs(ROOT)
        self.assertIn('synthesiser engine', recs['0033']['text'].split('## Explicitly not decided')[1].lower())

    def test_all_eleven_atmospheric_categories_are_listed(self):
        spec = self.spec()
        for cat in ('Dark evolving drones', 'Organic analogue-style pads', 'Eerie and spectral textures', 'Metallic and industrial resonance',
                    'Glass-like and crystalline textures', 'Organ-like harmonic atmospheres', 'Airy and noise-based textures',
                    'Restrained melodic leads', 'Subtle pulses', 'Unstable and dissonant harmonics', 'Warm and clean atmospheric textures'):
            self.assertIn(cat, spec)

    def test_performance_independence_provenance_and_no_runtime_download(self):
        spec = self.spec()
        self.assertIn('depends on neither the synthesiser engine', spec)
        self.assertIn('runtime downloads and network dependencies are prohibited', spec)
        self.assertIn('never replaces an approved or published stem silently', spec)
        self.assertIn('engine and engine version, profile and preset identity', spec)
        self.assertIn('approximately 1 GiB', spec)

    def test_investigations_and_roadmap_are_consistent(self):
        inv = g.investigations(ROOT)
        self.assertEqual({i: inv[i]['class'] for i in ('I23', 'I24', 'I25')}, {'I23': 'software', 'I24': 'hardware', 'I25': 'software'})
        ms = g.milestones(ROOT)
        self.assertIn('I23', ms['V8']['gating investigations'])
        self.assertNotIn('I24', ms['V8']['gating investigations'])
        self.assertNotIn('V10', g.closure(ms, 'V9'))


if __name__ == '__main__':
    unittest.main()
