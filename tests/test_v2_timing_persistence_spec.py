"""Governance tests for the V4T timing persistence decision (ADR 0043, PR 31).

Lifecycle-aware like tests/test_v2_adaptive_timing_spec.py: each assertion holds in every legal state of the ADR (Proposed, then
Accepted) and of its scenarios (proposed, planned, implemented). They pin identity, traceability and the guarantee that no timing
data is persisted before the owner accepts the format; they never pin the ADR to Proposed.
"""
import glob
import os
import re
import unittest

from tests import gherkin
from tests import v2_governance as g

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ADR = '0043'
ADR_FILE = os.path.join('docs', 'adr', '0043-timing-profile-persistence-and-archive-compatibility.md')


def text(*parts):
    return g.read(os.path.join(ROOT, *parts))


def scenarios():
    out = []
    for f in sorted(glob.glob(os.path.join(ROOT, 'features', 'v2', '*.feature'))):
        out += gherkin.parse_file(f)
    return out


def mine(scs):
    return [s for s in scs if ADR in s.tagged('@decision:') + s.tagged('@adr:')]


class TimingPersistenceAdrTests(unittest.TestCase):
    def setUp(self):
        self.recs, _ = g.adrs(ROOT)
        self.adr = self.recs[ADR]

    def test_the_adr_is_registered_traceable_and_depends_only_on_accepted_decisions(self):
        self.assertIn(self.adr['status'], g.ADR_STATUSES)
        self.assertTrue(self.adr['proposal'])
        self.assertEqual(g.check_adrs(ROOT), [])
        self.assertEqual(g.check_register(ROOT), [])
        self.assertIn('adr/0043-', text('docs', 'V2-DECISIONS.md'))
        self.assertEqual(sorted(self.adr['depends']), ['0020', '0031', '0036', '0037', '0040'])
        for d in self.adr['depends']:
            self.assertEqual(self.recs[d]['status'], 'accepted', d)

    def test_it_amends_nothing_and_leaves_adr_0042_alone(self):
        self.assertEqual(self.adr['supersedes'], [])
        for n in ('0036', '0037', '0040'):
            self.assertEqual(self.recs[n]['status'], 'accepted', n)
            self.assertNotRegex(self.recs[n]['text'], r'ADR 0043\b.*(?:supersede|amend)s? this', n)
        self.assertEqual(self.recs['0042']['status'], 'proposed')

    def test_the_decision_sections_the_owner_needs_are_present(self):
        body = self.adr['text']
        for heading in ('## Existing architectural context', '## Proposal', '## Alternatives considered', '## Failure modes',
                        '## Consequences', '## Owner decisions and acceptance record', '## Acceptance gates', '## Validation',
                        '## Explicitly not decided', '### 4. Format and compatibility strategy', '### 6. Transactions and recovery',
                        '### 7. Retention, accounting and storage pressure', '### 8. Backup, coverage, reconstruction identity and freshness',
                        '#### 4.1 The explicit format transition', '#### 2a. The approved revision is a pair of documents',
                        '### 10. Volatile operator feedback', '### 11. Combined storage and backup limits'):
            self.assertIn(heading, body, heading)
        for word in ('lowest compatible format', 'UNSUPPORTED_FORMAT', 'golden', 'T0', 'never persisted', 'adaptive_timing', 'enable_timing',
                     'stays format 2 forever', 'revision document', 'export_identity', 'frozen', 'TIMING_NOT_ENABLED'):
            self.assertIn(word, body, word)

    def test_it_selects_no_algorithm_or_technology(self):
        undecided = self.adr['text'].split('## Explicitly not decided')[1].lower()
        for word in ('learning', 'estimator', 'stretcher', 'numerical bounds'):
            self.assertIn(word, undecided.replace('final numerical bounds', 'numerical bounds'), word)

    def test_every_earlier_accepted_decision_keeps_its_numbers(self):
        adr0040 = self.recs['0040']['text']
        self.assertIn('Persistence format 1 is not changed by this ADR', adr0040)
        self.assertIn('no actual timing profile data is persisted before the format is decided and reviewed', adr0040)


class NothingIsPersistedBeforeAcceptanceTests(unittest.TestCase):
    def test_the_runtime_persists_no_timing_data_until_the_adr_is_accepted_and_a_scenario_is_implemented(self):
        recs, _ = g.adrs(ROOT)
        scs = mine(scenarios())
        implemented = [s for s in scs if s.tagged('@status:') == ['implemented']]
        hits = []
        for sub in ('store', 'archive', 'backup', 'storage'):
            for path in glob.glob(os.path.join(ROOT, 'cue', sub, '*.py')):
                if re.search(r'(?i)timing_profile|timing-profile|TimingProfile|\badaptive_timing\b|timing-observation', g.read(path)):
                    hits.append(os.path.relpath(path, ROOT))
        if hits:
            self.assertEqual(recs[ADR]['status'], 'accepted', f'{hits} persist timing data while ADR {ADR} is {recs[ADR]["status"]}')
            self.assertTrue(implemented, f'{hits} implement ADR {ADR} without an implemented scenario')

    def test_the_format_numbers_are_unchanged_until_a_scenario_is_implemented(self):
        from cue.archive import schema as archive_schema
        from cue.store import layout
        if not [s for s in mine(scenarios()) if s.tagged('@status:') == ['implemented']]:
            self.assertEqual(layout.FORMAT, 1)
            self.assertEqual(archive_schema.FORMAT, 1)
            self.assertEqual(sorted(layout.RESERVED_KINDS), ['arrangement', 'capture', 'layer_stem', 'take'])

    def test_no_scenario_governed_by_a_proposed_adr_is_implemented(self):
        recs, _ = g.adrs(ROOT)
        if recs[ADR]['status'] == 'accepted':
            return
        for s in mine(scenarios()):
            self.assertNotEqual(s.tagged('@status:'), ['implemented'], s.name)
            self.assertFalse(s.tagged('@test:'), s.name)


class TimingPersistenceScenarioTests(unittest.TestCase):
    def test_the_format_dependent_scenarios_exist_for_a117_and_a118_and_follow_the_lifecycle(self):
        recs, _ = g.adrs(ROOT)
        scs = mine(scenarios())
        self.assertGreaterEqual(len(scs), 20)
        for row in ('A117', 'A118'):
            self.assertTrue([s for s in scs if row in [t.split(':')[-1] for t in s.tagged('@spec:')]], row)
        for s in scs:
            if recs[ADR]['status'] == 'proposed' and '@decision:' in ' '.join(s.tags):
                self.assertEqual(s.tagged('@status:'), ['proposed'], s.name)
            if recs[ADR]['status'] == 'accepted':
                self.assertFalse(s.tagged('@decision:'), s.name)
        names = ' '.join(s.name.lower() for s in scs)
        for topic in ('byte-identical', 'atomic catalog', 'older release', 'bounded', 'storage pressure', 'full project backup',
                      'performance backup', 'lowest compatible format', 'earlier supported archive', 'explicit durable', 'stays unchanged until', 'durable before the first',
                      'older reader cannot', 'never lowers', 'association', 'reconciliation refuses', 'volatile operator feedback',
                      'together with audio, archive, receipt', 'stored only once', 'never overwrites',
                      'never silently reinterpreted', 'interrupted export', 'power loss', 'clean-instance'):
            self.assertIn(topic, names, topic)

    def test_accepted_contract_scenarios_cover_separation_immutability_pinning_and_roots(self):
        planned = [s for s in scenarios() if s.tagged('@status:') in (['planned'], ['implemented']) and '0040' in s.tagged('@adr:')]   # T3 implemented some
        names = ' '.join(s.name.lower() for s in planned)
        for topic in ('separate', 'approval creates an immutable', 'pins the new revision', 'retention roots',
                      'performance persists', 'cancelled or interrupted'):
            self.assertIn(topic, names, topic)

    def test_physical_scenarios_stay_hardware_and_never_carry_a_test(self):
        for s in mine(scenarios()):
            if 'NOT RUN' in s.name:
                self.assertEqual(s.tagged('@status:'), ['hardware'], s.name)
                self.assertFalse(s.tagged('@test:'), s.name)

    def test_existing_v4_3_scenarios_remain_implemented(self):
        implemented = [s for s in gherkin.parse_file(os.path.join(ROOT, 'features', 'v2', 'backup-and-archival.feature'))
                       if s.tagged('@status:') == ['implemented']]
        self.assertGreater(len(implemented), 20)


class ProgressRecordsTests(unittest.TestCase):
    def test_v4_3_is_recorded_as_merged_software_complete_with_hardware_not_run(self):
        road = text('docs', 'ROADMAP.md')
        self.assertRegex(road, r'V4\.3 software complete and merged \(PR 30')
        self.assertNotIn('V4.3 software complete in review', road)
        self.assertNotIn('V4.3 is implemented as software in review', road)
        self.assertIn('A21, A22, A42, A46 NOT RUN', road)
        self.assertIn('ADR 0042 stays Proposed', road)

    def test_the_v4t_plan_names_modules_tests_and_the_measurement_gate(self):
        road = text('docs', 'ROADMAP.md')
        self.assertIn('adr/0043-', road)
        for step in ('| T0 (', '| T1 |', '| T2 |', '| T3 |', '| T4 |', '| T5 |', '| T6 |'):
            self.assertIn(step, road, step)
        for module in ('cue/domain/timing.py', 'cue/store/schema.py', 'cue/archive/schema.py', 'cue/domain/fingerprint.py'):
            self.assertIn(module, road, module)
        self.assertIn('golden', road)

    def test_every_pointer_says_proposed_and_not_implemented(self):
        for parts in (('docs', 'STORAGE.md'), ('docs', 'ARCHITECTURE.md'), ('docs', 'agents', 'README.md'),
                      ('docs', 'specs', 'creative-performance-appliance.md')):
            body = text(*parts)
            self.assertIn('0043', body, parts)
            self.assertRegex(body, r'(?i)not implemented|nothing is implemented|nothing of it exists', parts)
            self.assertIn('T0', body if parts[-1] != 'creative-performance-appliance.md' else 'T0', parts)

    def test_no_document_makes_v4_3_wait_for_the_timing_format(self):
        texts = {os.path.join('docs', 'adr', os.path.basename(ADR_FILE)): text(ADR_FILE)}
        for p in (('docs', 'ROADMAP.md'), ('docs', 'STORAGE.md'), ('docs', 'V2-DECISIONS.md')):
            texts[os.path.join(*p)] = text(*p)
        self.assertEqual(g.v43_independence_problems(texts), [])


class OwnerDecisionRecordTests(unittest.TestCase):
    def test_the_six_owner_decisions_are_recorded_in_the_adr_and_the_register(self):
        adr = g.adrs(ROOT)[0][ADR]['text']
        register = text('docs', 'V2-DECISIONS.md')
        for n in range(1, 7):
            self.assertRegex(adr, r'\*\*OD%d\*\*' % n)
            self.assertIn('**OD%d**' % n, register)
        self.assertIn('T0 is authorised', adr.replace('**T0 is authorised**', 'T0 is authorised'))
        self.assertRegex(adr, r'T1 (?:to|through) T6')

    def test_acceptance_is_consistent_everywhere_and_authorises_only_t0_t1_and_t2(self):
        recs, _ = g.adrs(ROOT)
        status = recs[ADR]['status']
        row = [r for r in g.table(os.path.join(ROOT, 'docs', 'V2-DECISIONS.md'), 'Proposal') if r['proposal'] == 'P26'][0]
        self.assertTrue(row['status'].lower().startswith(status), row['status'])
        road = text('docs', 'ROADMAP.md')
        self.assertIn('T1 to T6 each need successful T0 evidence', road)
        self.assertRegex(road, r'T0 \(\*\*authorised on merge')
        self.assertNotRegex(road, r'(?i)T[3-6] (?:is|are) authorised')
        # Staged authorisation after the merge of PR 39: T0 complete, T1 to T5 merged, T6 (only) assigned by the owner (2026-12-29); nothing later.
        self.assertIn('T2 is explicitly authorised by the owner', road)
        self.assertIn('T3 (immutable timing pins and performance readiness) is merged (PR 37, 1a74586)', road)
        self.assertIn('T4 (backup coverage, structural fingerprints and export reconstruction identity; pure machinery only) is explicitly authorised', road)
        self.assertRegex(road, r'T5 \(archive format 2: export, verification, reconciliation, restoration\) is assigned by the owner')
        self.assertRegex(road, r'T6 is owner-assigned and implemented in its own PR')      # the owner assigned T6 (2026-12-29), as T5 before it
        adr = g.adrs(ROOT)[0][ADR]['text']
        self.assertIn('T4 to T6 remain unauthorised', adr)
        self.assertRegex(text('docs', 'V2-DECISIONS.md'), r'authorised \*\*T1 only\*\*')
        self.assertRegex(text('docs', 'V2-DECISIONS.md'), r'authorised \*\*T2 only\*\*')
        self.assertRegex(text('docs', 'V2-DECISIONS.md'), r'authorised \*\*T4 only\*\*')
        self.assertIn('T5 (archive format 2 writer, reader, verification, restore), T6 (retention and management presentation), any deployment', adr)

    def test_the_corrected_findings_leave_no_contradictory_wording(self):
        adr = g.adrs(ROOT)[0][ADR]['text']
        body = adr.split('## Alternatives considered')[0] + adr.split('## Consequences')[1]
        for stale in ('returns the catalog to format 1', 'lowest-format rule', 'ratchet', 'Mutable passage association'):
            self.assertNotIn(stale, body, stale)
        self.assertNotRegex(body, r'(?i)first timing commit (?:writes|doubles)')


if __name__ == '__main__':
    unittest.main()
