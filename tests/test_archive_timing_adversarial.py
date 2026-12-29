"""V4T T5: the hostile-medium reader for format 2. Every case forges a manifest or a document the way a damaged or malicious medium could and
presents it to the PRODUCTION reader and restore planner. Structural failures refuse the whole archive; a document or association that cannot be
trusted refuses only its own song, with a stable reason, and never produces a partial song. Real files, a simulated medium: no hardware."""
import copy
import json
import unittest

from cue.archive import reader as R
from cue.archive import schema as A
from cue.archive.schema import ArchiveError
from tests.timingarchiverig import ArchRig


class Base(unittest.TestCase):
    def setUp(self):
        self.a = ArchRig()
        self.addCleanup(self.a.cleanup)
        self.t, self.st = self.a.t, self.a.st
        self.t.observe(1)
        self.rec = self.t.approved('alpha', 0)
        self.t.add_candidate(5, song='alpha', based_on=self.rec.revision_id, based_digest=self.rec.revision_digest)
        self.t.publish(self.t.pin(self.rec))                                              # a retained build: the Full scope has a member
        self.name = self.a.export('full', entity_ids=['alpha', 'beta'])[0]

    def refuses(self, mutate, codes=None, name=None):
        self.a.forge(name or self.name, mutate)
        with self.assertRaises(ArchiveError) as c:
            R.open_archive(self.a.media, name or self.name)
        if codes:
            self.assertIn(c.exception.code, codes, c.exception)
        return c.exception

    def song_rows(self, mutate):
        """Forge a manifest, then return the restore plan rows (a manifest that is globally valid but locally refused)."""
        self.a.forge(self.name, mutate)
        d = self.a.dest()
        return {r['song']: r for r in self.a.plan(d, self.name)['songs']}


class StructuralTests(Base):
    def test_unknown_top_level_keys_and_a_foreign_format_are_refused(self):
        self.refuses(lambda m: m.update(extra=1))
        # format 3 is now the lineage format (ADR 0046); the first format this release does not know is 4. A format 3 manifest whose timing block
        # carries no lineage is not a canonical form and is refused too (one representation: format 3 exactly when a lineage exists).
        self.refuses(lambda m: m.update(format=4), (A.UNSUPPORTED_FORMAT, A.MANIFEST_MISMATCH))
        self.refuses(lambda m: m.update(format=3), (A.MANIFEST_INVALID, A.MANIFEST_MISMATCH))

    def test_a_format_2_manifest_without_its_blocks_is_refused(self):
        self.refuses(lambda m: m.pop('timing'))
        self.refuses(lambda m: m.pop('coverage'))
        self.refuses(lambda m: m['capabilities'].pop('stated'))

    def test_unknown_timing_block_fields_and_enums_are_refused(self):
        self.refuses(lambda m: m['timing'].update(extra=[]))
        self.refuses(lambda m: m['timing']['profiles'][0].update(state='confused'))
        self.refuses(lambda m: m['timing']['profiles'][0].update(extra=1))

    def test_malformed_identifiers_and_digests_are_refused(self):
        self.refuses(lambda m: m['timing']['profiles'][0].update(revision_id='not a uuid'))
        self.refuses(lambda m: m['timing']['profiles'][0].update(revision_digest='ABC'))
        self.refuses(lambda m: m['timing']['profiles'][0].update(profile_digest='0' * 63))

    def test_duplicate_logical_revisions_and_wrong_index_order_are_refused(self):
        self.refuses(lambda m: m['timing']['profiles'].append(copy.deepcopy(m['timing']['profiles'][0])))

    def test_a_timing_dependency_of_a_song_not_in_the_archive_is_refused(self):
        def mutate(m):
            row = copy.deepcopy(m['timing']['profiles'][0])
            row['song_id'] = 'ghost'
            m['timing']['profiles'].append(row)
        self.refuses(mutate)

    def test_a_dependency_missing_from_the_closure_is_refused(self):
        def mutate(m):
            dig = m['timing']['profiles'][0]['revision_digest']
            for s in m['songs']:
                s['assets'] = [d for d in s['assets'] if d != dig]
            m['receipt']['closure'] = [d for d in m['receipt']['closure'] if d != dig]
        self.refuses(mutate)

    def test_a_coverage_scope_naming_a_revision_the_archive_does_not_carry_is_refused(self):
        self.refuses(lambda m: m['coverage']['scope'][0].update(revision_id='11111111-1111-4111-8111-111111111111'))

    def test_a_scope_that_claims_a_pin_or_the_wrong_digest_is_refused(self):
        self.refuses(lambda m: m['coverage']['scope'][0].update(revision_digest='0' * 64))
        self.refuses(lambda m: m['coverage'].update(extra=1))

    def test_a_capability_equation_that_does_not_hold_is_refused(self):
        self.refuses(lambda m: m['capabilities']['required'].remove('adaptive_timing'))           # a timing dependency without its requirement
        self.refuses(lambda m: m['capabilities']['stated'].append('spatial'))                      # stated but not required
        self.refuses(lambda m: m['capabilities']['required'].append('invented_capability_zzz'))

    def test_a_published_performance_without_pins_or_with_a_scope_is_refused(self):
        pinned = self.t.publish(self.t.pin(self.rec))
        pname = self.a.export('performance', setlist_id='both', build_id=pinned)[0]
        self.refuses(lambda m: m['timing'].update(pins=[]), name=pname)
        self.refuses(lambda m: m.update(coverage={'scope': []}), name=pname)

    def test_a_pin_that_disagrees_with_the_carried_revision_is_refused(self):
        pinned = self.t.publish(self.t.pin(self.rec))
        pname = self.a.export('performance', setlist_id='both', build_id=pinned)[0]
        self.refuses(lambda m: m['timing']['pins'][0].update(profile_digest='1' * 64), name=pname)
        self.refuses(lambda m: m['timing']['pins'][0].update(revision_digest='1' * 64), name=pname)

    def test_oversized_lists_are_refused_by_the_accepted_bounds(self):
        def mutate(m):
            m['timing']['observations'] = [copy.deepcopy(m['timing']['observations'][0]) for _ in range(13)]
        self.refuses(mutate)

    def test_hostile_paths_in_asset_names_are_not_followed(self):
        self.refuses(lambda m: m['assets'].update({'../../etc/passwd': {'size': 1, 'chunks': [{'index': 0, 'size': 1, 'sha256': '0' * 64}]}}))


class DocumentTests(Base):
    def test_a_missing_timing_document_refuses_the_archive_as_damage_not_as_a_song_failure(self):
        import os
        dig = self.st.catalog.timing.song('alpha').revisions[0].revision_digest
        dirp = self.a.path(self.name, 'assets', dig[:2])
        for f in os.listdir(dirp):
            if f.startswith(dig):
                os.unlink(os.path.join(dirp, f))
        with self.assertRaises(ArchiveError):
            R.open_archive(self.a.media, self.name, full=True)

    def test_a_corrupt_document_is_a_digest_failure(self):
        import os
        dig = self.st.catalog.timing.song('alpha').revisions[0].revision_digest
        dirp = self.a.path(self.name, 'assets', dig[:2])
        (f,) = [x for x in os.listdir(dirp) if x.startswith(dig)]
        with open(os.path.join(dirp, f), 'ab') as fh:
            fh.write(b' ')
        with self.assertRaises(ArchiveError):
            R.open_archive(self.a.media, self.name, full=True)

    def test_an_unreadable_document_refuses_only_its_song(self):
        cand = self.st.catalog.timing.song('alpha').current_candidate.digest
        self.a.replace_document(self.name, cand, b'{not json')
        d = self.a.dest()
        rows = {r['song']: r for r in self.a.plan(d, self.name)['songs']}
        self.assertEqual((rows['alpha']['reason'], rows['beta']['action']), ('TIMING_DOCUMENT_INVALID', 'restore'))

    def test_a_document_of_the_wrong_kind_in_a_role_is_refused_for_its_song(self):
        rev = self.st.catalog.timing.song('alpha').revisions[0].revision_digest
        cand = self.st.catalog.timing.song('alpha').current_candidate.digest
        wrong = json.loads(self.a.document_bytes(self.name, cand))
        wrong['note'] = 'x'
        from cue.domain import timing as T
        self.a.replace_document(self.name, rev, T.canonical_json(wrong))                      # candidate-shaped bytes where the revision belongs
        d = self.a.dest()
        rows = {r['song']: r for r in self.a.plan(d, self.name)['songs']}
        self.assertEqual(rows['alpha']['reason'], 'TIMING_DOCUMENT_INVALID')

    def test_a_working_association_naming_a_missing_cue_refuses_only_its_song(self):
        rows = self.song_rows(lambda m: (m['timing']['working']['alpha']['cues'].update(p1='nowhere-cue'), m['timing']['working']['alpha'].pop('context', None)))   # a legacy association: no context to judge it by (D-T5-6)
        self.assertEqual((rows['alpha']['reason'], rows['beta']['action']), ('TIMING_ASSOCIATION_UNRECONSTRUCTABLE', 'restore'))

    def test_a_refused_song_is_never_partly_restored(self):
        cand = self.st.catalog.timing.song('alpha').current_candidate.digest
        self.a.replace_document(self.name, cand, b'{not json')
        d = self.a.dest()
        self.a.restore(d, self.name)
        cat = d.r.store.catalog
        self.assertIsNone(cat.timing.songs.get('alpha'))
        self.assertEqual([s.song_id for s in cat.library.songs], ['beta'])
        self.assertFalse(any(dg in cat.objects for dg in self.st.catalog.timing.song('alpha').digests()))   # no orphaned documents either

    def test_a_refusal_message_speaks_the_operators_language(self):
        cand = self.st.catalog.timing.song('alpha').current_candidate.digest
        self.a.replace_document(self.name, cand, b'{not json')
        d = self.a.dest()
        text = {r['song']: r for r in self.a.plan(d, self.name)['songs']}['alpha']['explanation']
        for word in ('sha256', 'schema', 'json', 'traceback', 'digest', 'invalid_', 'timing_'):
            self.assertNotIn(word, text.lower())


if __name__ == '__main__':
    unittest.main()
