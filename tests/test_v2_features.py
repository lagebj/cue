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
        for cand in ('I18', 'I19', 'I23', 'I24'):
            self.assertNotIn(cand, ms['V8']['gating investigations'], cand)
        self.assertNotIn('V10', g.closure(ms, 'V9'))



class ConsolidatedSpecificationStructureTests(unittest.TestCase):
    """Structural consistency of the consolidated refinements (F01 to F05). Checks structure, not exact prose, and is
    lifecycle-aware: it never pins an ADR's or a scenario's status."""

    def text(self, *parts):
        return g.read(os.path.join(ROOT, *parts))

    def test_every_new_acceptance_row_has_one_existing_software_owner_that_depends_on_no_later_milestone(self):
        import re
        ms = g.milestones(ROOT)
        rows = g.table(os.path.join(ROOT, 'docs', 'ROADMAP.md'), 'Acceptance row')
        owned = {r['acceptance row']: r for r in rows}
        spec_rows, _ = g.spec_ids(self.text('docs', 'specs', 'creative-performance-appliance.md'))
        expected = {'A%d' % n for n in range(56, 104)}
        self.assertLessEqual(expected, spec_rows)
        self.assertEqual(sorted(expected - set(owned)), [])
        for a, r in owned.items():
            owner = re.match(r'V\d+', r['software contract owner'])
            self.assertTrue(owner and owner.group(0) in ms, a)
            for ext in re.findall(r'V\d+', r['extended by']):
                self.assertIn(ext, ms, a)
            # an owner never depends on its extender (nothing requires a later milestone)
            for ext in re.findall(r'V\d+', r['extended by']):
                self.assertNotIn(ext, g.closure(ms, owner.group(0)), a)

    def test_every_v2_feature_file_is_referenced_by_a_milestone_and_no_milestone_names_a_missing_file(self):
        import glob
        import re
        ms = g.milestones(ROOT)
        names = {os.path.splitext(os.path.basename(f))[0] for f in glob.glob(os.path.join(ROOT, 'features', 'v2', '*.feature'))}
        named = set()
        for r in ms.values():
            named |= {n for n in names if re.search(r'(?<![\w-])' + re.escape(n) + r'(?![\w-])', r['scenarios'])}
        self.assertEqual(sorted(names - named), [])
        self.assertIn('synthesis-palette', named)

    def test_foundational_milestones_do_not_depend_on_advanced_or_ai_milestones(self):
        ms = g.milestones(ROOT)
        for m in ('V7', 'V8'):
            self.assertFalse({'V9', 'V10', 'V11', 'V12'} & g.closure(ms, m), m)

    def test_adr_and_roadmap_investigation_references_exist_and_gates_are_software(self):
        import re
        inv = g.investigations(ROOT)
        recs, _ = g.adrs(ROOT)
        for num, r in recs.items():
            for i in set(re.findall(r'\bI\d\d\b', r['text'])):
                self.assertIn(i, inv, 'ADR %s names %s' % (num, i))
        for doc in ('docs/ROADMAP.md', 'docs/V2-DECISIONS.md', 'docs/V2-QUALIFICATION.md', 'docs/specs/creative-performance-appliance.md'):
            for i in set(re.findall(r'\bI\d\d\b', self.text(*doc.split('/')))):
                self.assertIn(i, inv, '%s names %s' % (doc, i))

    def test_the_admission_matrix_lists_every_required_operation_in_the_right_mode(self):
        spec = self.text('docs', 'specs', 'creative-performance-appliance.md')
        import re
        matrix = {}
        for line in spec.splitlines():
            cells = [c.strip() for c in line.strip().strip('|').split('|')]
            if line.startswith('|') and len(cells) == 3 and cells[0] not in ('Operation', '---'):
                matrix[cells[0].lower()] = cells[1]
        def mode(fragment):
            hits = [v for k, v in matrix.items() if fragment in k]
            self.assertEqual(len(hits), 1, fragment)
            return hits[0]
        for frag in ('select an instrument or synthesis profile', 'lock or unlock', 'change musical context',
                     'generate, regenerate', 'creative audition'):
            self.assertTrue(mode(frag).startswith('CREATIVE'), frag)
        for frag in ('provision factory instruments', 'provision synthesis engines', 'remove or replace installed instruments',
                     'remove or replace installed synthesis engines'):
            self.assertTrue(mode(frag).startswith('MANAGEMENT, idle'), frag)
        self.assertTrue(mode('playback of approved cues').startswith('PERFORMANCE'))
        self.assertIn('authorises no mutation', spec)

    def test_storage_ceilings_add_up_and_name_three_separate_categories(self):
        import re
        spec = self.text('docs', 'specs', 'creative-performance-appliance.md')
        m = re.search(r'((?:\d+ \([^)]*\) \+ )+\d+ \([^)]*\)) = (\d+) GiB, plus the (\d+) GiB reserve = (\d+) GiB', spec)
        self.assertTrue(m)
        addends = [int(x) for x in re.findall(r'(\d+) \(', m.group(1))]
        self.assertEqual(sum(addends), int(m.group(2)))
        self.assertEqual(int(m.group(2)) + int(m.group(3)), int(m.group(4)))
        for cat in ('instruments', 'synthesis assets', 'models'):
            self.assertIn(cat, m.group(1))
        self.assertIn('three separate categories', spec)

    def test_the_candidate_lifecycle_stages_are_defined_and_used_consistently(self):
        spec = self.text('docs', 'specs', 'creative-performance-appliance.md')
        for stage in ('Candidate investigation', 'Hardware qualification', 'Technology selection', 'Production provisioning'):
            self.assertIn(stage, spec)
        for doc in ('docs/V2-DECISIONS.md', 'docs/INVESTIGATIONS.md', 'docs/V2-QUALIFICATION.md'):
            self.assertIn('8.9', self.text(*doc.split('/')), doc)
        adr = g.adrs(ROOT)[0]['0033']['text']
        self.assertIn('Production provisioning', adr)
        self.assertIn("andidate investigation", adr)

    def test_obsolete_device_wording_survives_only_as_history(self):
        for doc in ('docs/specs/creative-performance-appliance.md', 'docs/V2-DECISIONS.md', 'docs/INVESTIGATIONS.md',
                    'docs/V2-QUALIFICATION.md'):
            for n, line in enumerate(self.text(*doc.split('/')).splitlines(), 1):
                if 'S10' in line:
                    self.assertRegex(line, r'(?i)formerly|superseded|earlier|history|historical|replaced', '%s:%d' % (doc, n))
        import glob
        for f in glob.glob(os.path.join(ROOT, 'features', 'v2', '*.feature')):
            self.assertNotIn('S10', g.read(f), f)

    def test_the_musical_context_reference_in_the_adr_points_at_the_musical_context_section(self):
        import re
        adr = g.adrs(ROOT)[0]['0024']['text']
        ctx = [l for l in adr.splitlines() if 'Musical context.' in l][0]
        self.assertRegex(ctx, r'spec §8\.7')
        spec = self.text('docs', 'specs', 'creative-performance-appliance.md')
        self.assertRegex(spec, r'(?m)^### 8\.7 Musical context')



class ContractAndTechnologyGateSeparationTests(unittest.TestCase):
    """Final remediation: contract and fixture work is not gated by candidate investigation or hardware, and the
    operation admission contract lives in one place. Structural; lifecycle-aware."""

    def text(self, *parts):
        return g.read(os.path.join(ROOT, *parts))

    def tiers(self):
        rows = g.table(os.path.join(ROOT, 'docs', 'ROADMAP.md'), 'Tier')
        return {r['tier'].lower(): r for r in rows}

    def test_v8_gates_by_purpose_separates_contract_from_technology_evidence(self):
        import re
        tiers = self.tiers()
        self.assertEqual(len(tiers), 3)
        contract = [r for k, r in tiers.items() if k.startswith('contract')][0]
        integration = [r for k, r in tiers.items() if k.startswith('real-engine')][0]
        inv = g.investigations(ROOT)
        contract_ids = set(re.findall(r'\bI\d\d\b', contract['investigations']))
        integration_ids = set(re.findall(r'\bI\d\d\b', integration['investigations']))
        self.assertTrue(contract_ids)
        for i in contract_ids:
            self.assertEqual(inv[i]['class'], 'software', i)
        # hardware evidence and per-candidate evaluation are never contract gates
        self.assertFalse({i for i in integration_ids if inv[i]['class'] == 'hardware'} & contract_ids)
        self.assertTrue({i for i in integration_ids if inv[i]['class'] == 'hardware'})
        self.assertNotIn('hardware', contract['needs'].lower().replace('no candidate investigation, engine selection or hardware', ''))
        # the milestone's own gating column carries only the contract tier
        v8_gates = set(re.findall(r'\bI\d\d\b', g.milestones(ROOT)['V8']['gating investigations']))
        self.assertLessEqual(v8_gates, contract_ids | {'I08'})
        for i in ('I18', 'I23'):
            self.assertIn(i, integration_ids)
            self.assertNotIn(i, v8_gates)

    def test_every_split_investigation_stays_listed_with_both_purposes(self):
        rows = g.table(os.path.join(ROOT, 'docs', 'INVESTIGATIONS.md'), 'Investigation')
        by = {r['investigation']: r for r in rows}
        inv = g.investigations(ROOT)
        for i in ('I18', 'I19', 'I20', 'I23', 'I24', 'I25'):
            self.assertIn(i, by)
            self.assertIn(i, inv)
        for i in ('I19', 'I24'):
            self.assertTrue(by[i]['contract and fixture evidence (gates contract development)'].lower().startswith('none'), i)
            self.assertEqual(inv[i]['class'], 'hardware')
        for i in ('I20', 'I25'):
            self.assertFalse(by[i]['contract and fixture evidence (gates contract development)'].lower().startswith('none'), i)

    def test_register_contract_gates_name_no_candidate_or_hardware_investigation_for_adr_0033(self):
        import re
        rows = {re.search(r'\[(\d{4})\]', r['adr']).group(1): r for r in g.table(os.path.join(ROOT, 'docs', 'V2-DECISIONS.md'), 'Proposal')
                if re.search(r'\[(\d{4})\]', r['adr'])}
        gate = rows['0033']['contract gate']
        for i in ('I18', 'I19', 'I23', 'I24'):
            self.assertNotIn(i, gate, i)

    def test_admission_matrix_is_restated_nowhere_else_and_default_deny_is_scoped(self):
        spec = self.text('docs', 'specs', 'creative-performance-appliance.md')
        adr = g.adrs(ROOT)[0]['0023']['text']
        bullet = [l for l in adr.splitlines() if l.startswith('- **Creative and instrument-management operations')]
        self.assertEqual(len(bullet), 1)
        self.assertIn('§10.4', bullet[0])
        self.assertNotIn('CREATIVE', bullet[0])
        self.assertNotIn('MANAGEMENT', bullet[0])
        self.assertNotIn('only in CREATIVE', adr)
        # one matrix table in the whole document set
        count = 0
        import glob
        for f in glob.glob(os.path.join(ROOT, 'docs', '**', '*.md'), recursive=True):
            count += len([l for l in g.read(f).splitlines() if l.startswith('| Operation | Admitted mode')])
        self.assertEqual(count, 1)
        self.assertIn('within the scope of this matrix', spec)
        names = {s.name for s in g.v2_scenarios(ROOT)}
        self.assertIn('Default deny does not exclude operations authorised elsewhere', names)



class CreativeSessionAndReviewStructureTests(unittest.TestCase):
    """Third refinement (spec 8.10 and 8.11). Structural and lifecycle-aware."""

    def text(self, *parts):
        return g.read(os.path.join(ROOT, *parts))

    def test_the_session_and_review_rows_have_scenarios_in_the_new_feature_files(self):
        rows, _ = g.spec_ids(self.text('docs', 'specs', 'creative-performance-appliance.md'))
        new_rows = {'A%d' % n for n in range(86, 104)}
        self.assertLessEqual(new_rows, rows)
        covered = set()
        for name in ('creative-sessions', 'review-and-audition'):
            path = os.path.join(ROOT, 'features', 'v2', name + '.feature')
            self.assertTrue(os.path.exists(path), name)
            for s in gherkin.parse_file(path):
                covered |= set(s.tagged('@spec:'))
        self.assertEqual(sorted(new_rows - covered), [])

    def test_session_and_review_scenarios_do_not_claim_more_than_their_decision_status(self):
        recs, _ = g.adrs(ROOT)
        for name in ('creative-sessions', 'review-and-audition'):
            for s in gherkin.parse_file(os.path.join(ROOT, 'features', 'v2', name + '.feature')):
                st = s.tagged('@status:')
                self.assertEqual(len(st), 1)
                self.assertIn(st[0], ('proposed', 'planned', 'hardware', 'implemented'), s.name)
                if st[0] == 'implemented':
                    self.assertTrue(s.tagged('@test:'), s.name)

    def test_the_foundational_session_and_review_milestones_need_no_hardware_ai_or_later_milestones(self):
        ms = g.milestones(ROOT)
        self.assertTrue(ms['V7']['hardware to progress'].lower().startswith('none'))
        for m in ('V7',):
            self.assertFalse({'V5', 'V6', 'V8', 'V9', 'V10', 'V11', 'V12'} & g.closure(ms, m), m)
        for i in ('I26',):
            self.assertIn(i, ms['V7']['gating investigations'])
            self.assertEqual(g.investigations(ROOT)[i]['class'], 'software')
        self.assertEqual(g.investigations(ROOT)['I27']['class'], 'hardware')
        self.assertNotIn('I27', ms['V7']['gating investigations'])

    def test_session_commands_are_in_the_single_admission_matrix_and_creative_only(self):
        spec = self.text('docs', 'specs', 'creative-performance-appliance.md')
        modes = {}
        for line in spec.splitlines():
            cells = [c.strip() for c in line.strip().strip('|').split('|')]
            if line.startswith('|') and len(cells) == 3 and '`' in cells[2]:
                modes[cells[0].lower()] = cells[1]
        for frag in ('creative session', 'start or stop a capture', 'request or queue generation', 'creative audition'):
            hits = [v for k, v in modes.items() if frag in k]
            self.assertEqual(len(hits), 1, frag)
            self.assertTrue(hits[0].startswith('CREATIVE'), frag)

    def test_adrs_refine_rather_than_edit_accepted_decisions(self):
        recs, _ = g.adrs(ROOT)
        for num in ('0016', '0017', '0018'):
            self.assertEqual(recs[num]['status'], 'accepted')
            self.assertNotIn('Creative Session', recs[num]['text'])
        for num in ('0020', '0023', '0024', '0025', '0027', '0031'):
            self.assertRegex(recs[num]['text'], r'(?i)session', num)
        self.assertIn('C20', self.text('docs', 'specs', 'reconciliation.md'))

    def test_session_pass_ids_in_the_roadmap_and_acceptance_ownership_table_agree(self):
        owners = {r['acceptance row']: r for r in g.table(os.path.join(ROOT, 'docs', 'ROADMAP.md'), 'Acceptance row')}
        for n in range(86, 104):
            self.assertIn('A%d' % n, owners)
        ms = g.milestones(ROOT)
        for vid in ('V1', 'V2', 'V4', 'V5', 'V7', 'V11'):
            joined = ' '.join(ms[vid].values())
            self.assertRegex(joined, r'(?i)session|review|audition', vid)



class FinalOwnerDecisionTests(unittest.TestCase):
    """OD-01 to OD-04 (2026-12-25), F06 and F07. Structural: never pins prose or ADR numbers beyond the clarification itself."""

    def text(self, *parts):
        return g.read(os.path.join(ROOT, *parts))

    def test_od01_clarifies_adr_0017_without_rewriting_or_superseding_it(self):
        recs, _ = g.adrs(ROOT)
        self.assertEqual(recs['0034']['status'], 'accepted')
        self.assertEqual(recs['0017']['status'], 'accepted')
        self.assertIn('0034', recs['0017']['text'])
        self.assertNotRegex(recs['0034']['text'], r'(?m)^Supersedes:')
        self.assertIn('Clarifies: ADR 0017', recs['0034']['text'])
        self.assertIn('2026-12-25', recs['0034']['text'])
        self.assertIn('resolved', self.text('docs', 'specs', 'reconciliation.md').lower())
        self.assertRegex(self.text('docs', 'specs', 'reconciliation.md'), r'C20 \|[^\n]*Resolved by owner decision OD-01')

    def test_all_four_owner_decisions_are_recorded_in_register_reconciliation_and_spec(self):
        for od in ('OD-01', 'OD-02', 'OD-03', 'OD-04'):
            for doc in (('docs', 'V2-DECISIONS.md'), ('docs', 'specs', 'creative-performance-appliance.md')):
                self.assertIn(od, self.text(*doc), (od, doc))
        self.assertIn('OD-0', self.text('docs', 'specs', 'reconciliation.md'))

    def test_no_unrelated_proposed_adr_was_accepted(self):
        recs, _ = g.adrs(ROOT)
        accepted = {n for n, r in recs.items() if r['status'] == 'accepted'}
        for n in ('0024', '0025', '0026', '0027', '0033'):
            self.assertEqual(recs[n]['status'], 'proposed', n)
        self.assertEqual(recs['0019']['status'], 'accepted')    # owner decision 2026-12-29 (V5 prompt); ADR 0029 (the backend) stays Proposed
        self.assertEqual(recs['0029']['status'], 'proposed')
        for n in ('0020', '0031', '0035', '0036', '0037'):     # owner decisions of 2026-12-26 (V4 prompt; 0037 at the PR 27 review); persistence stays Proposed
            self.assertEqual(recs[n]['status'], 'accepted', n)
        self.assertIn('0034', accepted)
        self.assertIn('0023', accepted)    # owner decision 2026-12-26; the transport ADR 0026 stays Proposed above

    def test_draft_operations_are_in_the_matrix_with_the_agreed_modes(self):
        spec = self.text('docs', 'specs', 'creative-performance-appliance.md')
        rows = {}
        for line in spec.splitlines():
            cells = [c.strip() for c in line.strip().strip('|').split('|')]
            if line.startswith('|') and len(cells) == 3 and '`' in cells[2]:
                rows[cells[0].lower()] = cells[1]
        def mode(fragment):
            hits = [v for k, v in rows.items() if fragment in k]
            self.assertEqual(len(hits), 1, fragment)
            return hits[0]
        self.assertTrue(mode('provisional song draft').startswith('CREATIVE or MANAGEMENT'))
        self.assertTrue(mode('associate captures and takes with a draft').startswith('CREATIVE'))
        self.assertTrue(mode('publish a song revision').startswith('MANAGEMENT'))
        self.assertTrue(mode('manage performance setlists').startswith('MANAGEMENT'))
        self.assertTrue(mode('cancel a selected pending job').startswith('CREATIVE'))
        self.assertTrue(mode('select an audition route').startswith('CREATIVE'))

    def test_the_integration_checkpoint_adds_no_edge_between_v5_and_v7_and_precedes_v12(self):
        ms = g.milestones(ROOT)
        self.assertNotIn('V7', g.closure(ms, 'V5'))
        self.assertNotIn('V5', g.closure(ms, 'V7'))
        self.assertTrue({'V5', 'V7'} <= g.closure(ms, 'V12'))
        rows = {r['checkpoint']: r for r in g.table(os.path.join(ROOT, 'docs', 'ROADMAP.md'), 'Checkpoint')}
        ic1 = [r for k, r in rows.items() if k.startswith('IC1')]
        self.assertEqual(len(ic1), 1)
        self.assertIn('V5', ic1[0]['requires'])
        self.assertIn('V7', ic1[0]['requires'])
        self.assertIn('V12', ic1[0]['must complete before'])
        self.assertIn('IC1', ' '.join(ms['V12'].values()))
        # the question is closed, not left open next to its resolution
        spec = self.text('docs', 'specs', 'creative-performance-appliance.md')
        self.assertNotIn('is an open owner decision (', spec)
        self.assertNotIn('whether authored cue preview of creative drafts may precede V12', spec)

    def test_stop_semantics_are_not_contradicted_elsewhere(self):
        spec = self.text('docs', 'specs', 'creative-performance-appliance.md')
        self.assertNotIn('STOP requests cancellation and leaves a consistent draft; if no operation', spec)
        self.assertNotIn('STOP CAPTURE / GENERATION / AUDITION; safe cancellation', spec)
        self.assertIn('foreground', spec)
        names = [s.name for s in gherkin.parse_file(os.path.join(ROOT, 'features', 'v2', 'creative-sessions.feature'))]
        for needle in ('STOP while only pending jobs', 'STOP while only background', 'STOP during a capture while background', 'STOP during an audition while background', 'explicitly selected foreground generation', 'cancellation of one background job', 'cancellation of one or several pending jobs', 'PERFORMANCE termination behaviour is unchanged', 'disconnects during a capture', 'pending queue survives'):
            self.assertTrue(any(needle.lower() in n.lower() for n in names), needle)

    def test_stereo_audition_scenarios_and_the_strict_performance_boundary_exist(self):
        names = [s.name.lower() for s in gherkin.parse_file(os.path.join(ROOT, 'features', 'v2', 'review-and-audition.feature'))]
        for needle in ('stereo-only usb interface', 'individual rendered layer is auditioned through an explicitly selected stereo', 'stereo composite preview combines', 'authored multichannel preview preserves', 'unqualified or invalid audition route', 'level and peak', 'published routing is unchanged', 'returning to performance', 'insufficient physical outputs', 'usb-only stereo playback is unchanged'):
            self.assertTrue(any(needle in n for n in names), needle)
        for s in gherkin.parse_file(os.path.join(ROOT, 'features', 'v2', 'review-and-audition.feature')):
            if 'stereo' in s.name.lower() and s.tagged('@status:') == ['hardware']:
                self.assertFalse(s.tagged('@test:'))

    def test_the_governing_status_of_every_new_scenario_is_honest(self):
        for name in ('creative-sessions', 'review-and-audition'):
            for s in gherkin.parse_file(os.path.join(ROOT, 'features', 'v2', name + '.feature')):
                self.assertNotEqual(s.tagged('@status:'), ['implemented'], s.name)


if __name__ == '__main__':
    unittest.main()
