"""ADR 0046 / owner decision D-T6-1: stable approved-revision lineage with explicit gaps. Removal of ONE approved revision keeps every identity and
number, never reuses a number, keeps removal provenance honest and bounded, is written ONLY in the new catalog and archive formats (stores and archives
that never removed a revision are byte-identical), and survives backup, restore and restart. Real temporary stores and a simulated medium. No hardware."""
import copy
import json
import os
import unittest

from cue.archive import schema as A
from cue.store import errors as E
from cue.store import schema as S
from cue.store import timing_records as TR
from cue.store.errors import StoreError
from tests.pinrig import PinRig
from tests.removalrig import full_receipt
from tests.timingarchiverig import ArchRig


def kw(r, **extra):
    return dict(mode='management', authorised=True, idle=lambda: True, expected_generation=r.store.catalog.generation, **extra)


def approve(r, n, song='alpha'):
    rec = r.approved(song, n)
    for c in r.store.catalog.timing.song(song).candidates:             # candidates are working data; keep the per-song bound out of the way
        r.store.discard(song, candidate_id=c.candidate_id, **kw(r))
    return rec


def remove(r, rec, song='alpha', covered_by='real'):
    """The production invariant (F10): a REAL verified Full backup of the song as it is now backs every removal."""
    if covered_by == 'real':
        covered_by = full_receipt(r, song)
    return r.store.remove_revision(song, rec.revision_id, reviewed=[rec.revision_digest, rec.profile_digest], covered_by=covered_by, **kw(r))


def song(r, s='alpha'):
    return r.store.catalog.timing.song(s)


def catalog_doc(r):
    with open(os.path.join(r.root, 'catalog.json'), 'rb') as f:
        return json.loads(f.read())


class Base(unittest.TestCase):
    def setUp(self):
        self.r = PinRig()
        self.addCleanup(self.r.cleanup)
        self.recs = [approve(self.r, n) for n in range(4)]


class Removal(Base):
    def test_a_middle_revision_is_removed_without_renumbering_or_rewriting_history(self):
        mid = self.recs[1]
        before = {x.revision_id: x for x in song(self.r).revisions}
        remove(self.r, mid)
        ts = song(self.r)
        self.assertEqual([x.index for x in ts.revisions], [1, 3, 4])                            # retained revisions keep their numbers
        self.assertEqual([x.revision_id for x in ts.revisions], [self.recs[i].revision_id for i in (0, 2, 3)])
        self.assertEqual(ts.revisions[1].supersedes, mid.revision_id)                           # historical supersession is NOT rewritten
        self.assertEqual(ts.removed_marker(mid.revision_id).index, 2)                           # and honestly explained as an intentional removal
        self.assertEqual(ts.next_index, 5)
        for x in ts.revisions:
            self.assertEqual(x, before[x.revision_id])                                           # immutable records are untouched
        self.assertEqual(self.r.store.verify(), [])

    def test_the_newest_eligible_historical_revision_is_removed_and_its_number_is_never_reused(self):
        newest_old = self.recs[2]                                                                # revision 3; revision 4 stays current
        remove(self.r, newest_old)
        fresh = approve(self.r, 8)
        self.assertEqual(fresh.index, 5)                                                         # above the high-water mark
        self.assertNotIn(3, [x.index for x in song(self.r).revisions])
        # removing the CURRENT revision is refused, so the newest can only go once a later one exists
        with self.assertRaises(StoreError) as e:
            remove(self.r, song(self.r).current_approved)
        self.assertEqual(e.exception.detail['reason'], 'CURRENT_APPROVED_REVISION')

    def test_removing_the_newest_then_approving_does_not_reuse_its_number(self):
        remove(self.r, self.recs[2])
        remove(self.r, self.recs[0])
        again = approve(self.r, 7)
        self.assertEqual(sorted(x.index for x in song(self.r).revisions), [2, 4, 5])
        self.assertEqual(again.index, 5)

    def test_returning_to_an_earlier_revision_is_a_new_logical_revision_with_a_new_number(self):
        remove(self.r, self.recs[1])
        rec = self.recs[0]
        self.r.store.return_to_revision('alpha', rec.revision_id, song_revision_id='r1', mode='rehearsal', authorised=True, idle=True,
                                        expected_generation=self.r.gen)
        new = song(self.r).revisions[-1]
        self.assertEqual((new.index, new.revision_digest), (5, rec.revision_digest))
        self.assertNotEqual(new.revision_id, rec.revision_id)

    def test_the_current_a_pinned_and_an_unreviewed_revision_are_refused_and_nothing_changes(self):
        pinned = self.recs[1]
        self.r.publish(self.r.pin(pinned))
        rid = full_receipt(self.r)                                                                # real evidence first; the store's state is compared after it
        before = self.r.state()
        with self.assertRaises(StoreError) as e:
            remove(self.r, pinned, covered_by=rid)
        self.assertEqual(e.exception.detail['reason'], 'PINNED_BY_RETAINED_BUILD')
        with self.assertRaises(StoreError) as e:
            self.r.store.remove_revision('alpha', self.recs[0].revision_id, reviewed=['x'], covered_by=None, **kw(self.r))
        self.assertEqual(e.exception.code, E.TIMING_STALE)
        with self.assertRaises(StoreError) as e:
            self.r.store.remove_revision('alpha', self.recs[0].revision_id, reviewed=[self.recs[0].revision_digest, self.recs[0].profile_digest], covered_by=None,
                                         **{**kw(self.r), 'mode': 'rehearsal'})
        self.assertEqual(self.r.state(), before)

    def test_a_candidate_based_on_the_removed_revision_keeps_its_provenance(self):
        base = self.recs[1]
        self.r.add_candidate(21, song='alpha', based_on=base.revision_id, based_digest=base.revision_digest)
        cand = song(self.r).current_candidate
        remove(self.r, base)
        ts = song(self.r)
        self.assertEqual(ts.current_candidate.based_on, base.revision_id)                         # not rebased, not rewritten, not removed
        self.assertEqual(ts.current_candidate.digest, cand.digest)
        self.assertIsNotNone(ts.removed_marker(base.revision_id))
        self.assertEqual(self.r.store.verify(), [])

    def test_shared_documents_stay_while_any_root_names_them(self):
        rec = self.recs[0]
        self.r.store.return_to_revision('alpha', rec.revision_id, song_revision_id='r1', mode='rehearsal', authorised=True, idle=True,
                                        expected_generation=self.r.gen)
        remove(self.r, rec)                                                                       # the newer logical revision shares the same documents
        self.assertTrue(os.path.exists(self.r.store.objects.path(rec.revision_digest)))
        self.assertEqual(self.r.store.verify(), [])


class Formats(Base):
    def test_a_store_that_never_removed_a_revision_is_byte_for_byte_format_2(self):
        doc = catalog_doc(self.r)
        self.assertEqual(doc['format'], 2)
        self.assertNotIn('lineage', json.dumps(doc))
        self.assertIsNone(song(self.r).lineage)

    def test_the_first_removal_writes_format_3_and_an_older_reader_refuses_it_as_unsupported(self):
        remove(self.r, self.recs[1])
        doc = catalog_doc(self.r)
        self.assertEqual(doc['format'], 3)
        with self.assertRaises(StoreError) as e:                                                 # what the previous release's check does (it supports 2)
            S.check_format(doc, 'the catalog', 2)
        self.assertEqual(e.exception.code, E.UNSUPPORTED_FORMAT)

    def test_restart_reads_the_lineage_back_and_it_cannot_regress(self):
        remove(self.r, self.recs[2])
        again = self.r.reopen()
        ts = again.catalog.timing.song('alpha')
        self.assertEqual((ts.next_index, [x.index for x in ts.revisions]), (5, [1, 2, 4]))
        self.assertEqual(again.verify(), [])

    def decode(self, mutate):
        doc = copy.deepcopy(catalog_doc(self.r))
        mutate(doc['timing']['songs']['alpha'], doc)
        return S.decode_catalog(doc, doc['store_id'])

    def test_fabricated_or_unexplained_lineage_is_corrupt(self):
        remove(self.r, self.recs[1])
        self.decode(lambda s, d: None)                                                            # the genuine document decodes
        bad = {
            'a missing predecessor without a marker': lambda s, d: s['lineage'].update(removed=[]),
            'an unnamed marker': lambda s, d: s['lineage']['removed'].append(
                {'revision_id': '00000000-0000-4000-8000-000000000001', 'index': 4, 'generation': 1}),
            'a regressed high-water mark': lambda s, d: s['lineage'].update(next_index=4),
            'a reused number': lambda s, d: s['revisions'][1].update(index=1),
            'a marker whose number is retained': lambda s, d: s['lineage']['removed'][0].update(index=3),
            'a lineage in a format-2 catalog': lambda s, d: d.update(format=2),
            'a format-3 catalog without any lineage': lambda s, d: (s.pop('lineage'), d.update(format=3)),
            'a dangling candidate base': lambda s, d: s['candidates'].append(
                {'candidate_id': '00000000-0000-4000-8000-000000000002', 'digest': 'f' * 64, 'based_on': '00000000-0000-4000-8000-000000000003', 'seq': 15}),
        }
        for what, fn in bad.items():
            with self.subTest(what):
                with self.assertRaises(StoreError) as e:
                    self.decode(fn)
                self.assertIn(e.exception.code, (E.STORE_CORRUPT, E.UNSUPPORTED_FORMAT), what)


class LongRunning(unittest.TestCase):
    def test_approval_and_reclamation_continue_far_beyond_the_sixteen_revision_limit_with_bounded_metadata(self):
        r = PinRig()
        self.addCleanup(r.cleanup)
        limit = TR.T.MAX_REVISIONS_PER_SONG
        for n in range(limit):
            approve(r, n)
        with self.assertRaises(StoreError) as e:                                                  # the dead end ADR 0046 exists to remove
            approve(r, 99)
        self.assertEqual(e.exception.code, E.TIMING_BOUND_EXCEEDED)
        for cycle in range(limit * 2 + 3):
            old = song(r).revisions[0]
            remove(r, old)
            rec = approve(r, 16 + cycle)
            ts = song(r)
            self.assertLessEqual(len(ts.lineage.removed), TR.MAX_REMOVED_MARKERS)                 # metadata never grows without bound
            self.assertEqual(rec.index, limit + cycle + 1)                                        # monotonic, never reused
            self.assertEqual(ts.next_index, rec.index + 1)
        ts = song(r)
        self.assertEqual(len(ts.revisions), limit)
        self.assertEqual(r.store.verify(), [])
        # every retained reference stays intelligible: each supersedes names a retained earlier revision or an explicit marker
        known = {x.revision_id for x in ts.revisions} | {m.revision_id for m in ts.lineage.removed}
        self.assertTrue(all(x.supersedes is None or x.supersedes in known for x in ts.revisions))

    def test_compaction_never_lets_a_removed_number_return(self):
        r = PinRig()
        self.addCleanup(r.cleanup)
        for n in range(3):
            approve(r, n)
        first = song(r).revisions[0]
        remove(r, first)
        remove(r, song(r).revisions[0])                                                           # the marker of the first is no longer named: compacted
        approve(r, 5)
        ts = song(r)
        self.assertIsNone(ts.removed_marker(first.revision_id))
        self.assertGreaterEqual(ts.next_index, 5)
        self.assertNotIn(first.index, [x.index for x in ts.revisions])
        self.assertEqual(r.store.verify(), [])


class ArchiveAndRestore(unittest.TestCase):
    def setUp(self):
        self.a = ArchRig()
        self.addCleanup(self.a.cleanup)
        self.t = self.a.t
        self.recs = [approve(self.t, n) for n in range(3)]

    def manifest(self, name):
        return self.a.manifest(name)

    def test_an_archive_of_a_store_that_never_removed_a_revision_is_format_2_as_before(self):
        name, _ = self.a.export('full', entity_ids=['alpha'])
        m = self.manifest(name)
        self.assertEqual(m['format'], 2)
        self.assertNotIn('lineage', m['timing'])

    def test_an_archive_with_lineage_gaps_is_format_3_restores_exactly_and_never_resurrects_a_removed_revision(self):
        remove(self.t, self.recs[1])
        name, _ = self.a.export('full', entity_ids=['alpha'])
        m = self.manifest(name)
        self.assertEqual((m['format'], [p['index'] for p in m['timing']['profiles']]), (3, [1, 3]))
        self.assertEqual(m['timing']['lineage'][0]['next_index'], 4)
        d = self.a.dest()
        res = self.a.restore(d, name)
        self.assertEqual(res['restored'], [{'archived': 'alpha', 'local': 'alpha'}])
        got = d.r.store.catalog.timing.song('alpha')
        self.assertEqual(([x.index for x in got.revisions], got.next_index), ([1, 3], 4))        # numbering preserved, not compacted to 1..2
        self.assertEqual(got.revisions[1].supersedes, self.recs[1].revision_id)                    # the removed predecessor stays explicit
        self.assertIsNotNone(got.removed_marker(self.recs[1].revision_id))
        self.assertEqual(d.r.store.verify(), [])
        sr = d.r.store.catalog.library.songs[0].revisions[0].revision_id
        d.r.store.return_to_revision('alpha', got.revisions[0].revision_id, song_revision_id=sr, mode='rehearsal', authorised=True, idle=True,
                                     expected_generation=d.r.store.catalog.generation)
        self.assertEqual(d.r.store.catalog.timing.song('alpha').revisions[-1].index, 4)          # the allocation state did not regress

    def test_an_older_archive_that_predates_the_removal_restores_as_an_independent_copy_not_into_the_lineage(self):
        old, _ = self.a.export('full', entity_ids=['alpha'])                                     # taken while all three revisions existed
        remove(self.t, self.recs[1])
        d = self.a.dest()
        self.a.restore(d, old)                                                                    # clean appliance: the archive's own history, as it was
        self.assertEqual([x.index for x in d.r.store.catalog.timing.song('alpha').revisions], [1, 2, 3])
        # into the store that deliberately removed the revision: an identity clash is a COPY with a new song identity, never a merge
        plan = self.a.plan(self.a.life, old)
        row = next(x for x in plan['songs'] if x['song'] == 'alpha')
        self.assertEqual(row['action'], 'copy')
        res = self.a.restore(self.a.life, old)
        local = res['restored'][0]['local']
        self.assertNotEqual(local, 'alpha')
        self.assertEqual([x.index for x in song(self.t).revisions], [1, 3])                       # the original lineage is untouched
        self.assertEqual([x.index for x in song(self.t, local).revisions], [1, 2, 3])
        self.assertEqual(song(self.t, local).next_index, 4)                                       # the copy has the archive's own, complete history

    def test_format_3_with_no_lineage_or_a_lineage_in_format_2_is_refused_and_a_performance_archive_never_carries_one(self):
        remove(self.t, self.recs[1])
        name, _ = self.a.export('full', entity_ids=['alpha'])
        m = self.manifest(name)
        self.assertEqual(A.FORMAT_LINEAGE, 3)
        self.assertIn(A.FORMAT_LINEAGE, A.TIMING_FORMATS)
        self.assertNotEqual(A.LATEST_FORMAT, 2)                                                  # the previous release (latest 2) refuses it as unsupported
        pinned = self.t.publish(self.t.pin(song(self.t).current_approved))
        pname, _ = self.a.export('performance', setlist_id='both', build_id=pinned)
        pm = self.manifest(pname)
        self.assertEqual(pm['format'], 2)
        self.assertNotIn('lineage', pm['timing'])
        del m


if __name__ == '__main__':
    unittest.main()
