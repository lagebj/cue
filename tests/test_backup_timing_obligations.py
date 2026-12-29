"""V4T T4 remediation F03 (PR 38): the three notions kept apart.

1. PHYSICAL classification of an object (one role, playback first).
2. LOGICAL obligations: playback = the scope's pins and their documents; editable = actual retained editable timing state (observations,
   candidates, the working association, UNPINNED approved or retired revisions). A pinned revision is not an extra editable obligation
   merely because a Full archive would also carry it.
3. The complete reconstruction state of the FULL fingerprint (everything, including the state of pinned revisions).

The expectations are written from ADR 0043 section 8, with explicit digests and hand-built synthetic receipts, not from the implementation's
own classification. Synthetic receipts are controlled test evidence only; no timing-aware archive exists before T5."""
import unittest
from dataclasses import replace

from cue.domain import reconstruction as RC
from cue.domain import fingerprint as FP
from cue.storage import inventory as I
from cue.store import timing_records as TR
from tests.coveragerig import CoverageRig

RET = dict(mode='rehearsal', authorised=True, idle=True)


class Base(unittest.TestCase):
    def setUp(self):
        self.r = CoverageRig()
        self.addCleanup(self.r.cleanup)

    def k(self, *digests):
        return {self.r.key(d) for d in digests}

    def docs(self, rec):
        return self.k(rec.revision_digest, rec.profile_digest)

    def perf(self, rid, bid, extra=(), drop=(), revs=None):
        pb = self.r.pb(bid)
        t = self.r.build_timing(bid)
        keys = {self.r.key(d) for p in pb.pins for d in (p.revision_digest, p.profile_digest)}
        closure = (self.r.audio_keys() | keys | set(extra)) - set(drop)
        return self.r.receipt(rid, 'alpha', 'performance', closure, self.r.fps('alpha', 'performance', t))

    def reset_working(self):
        ts = self.r.store.catalog.timing.song('alpha')
        self.r.store.reset('alpha', reviewed=sorted({o.digest for o in ts.observations} | {c.digest for c in ts.candidates}),
                           mode='management', authorised=True, idle=True, expected_generation=self.r.gen)


class PinnedOnlyTests(Base):
    def setUp(self):
        super().setUp()
        self.rec = self.r.approved('alpha', 0)
        self.bid = self.r.publish(self.r.pin(self.rec))
        self.reset_working()                       # nothing but the pinned revision remains
        ts = self.r.store.catalog.timing.song('alpha')
        assert (ts.observations, ts.candidates, ts.working, len(ts.revisions)) == ((), (), {}, 1)

    def test_no_editable_obligation_is_invented_and_physical_roles_are_all_playback(self):
        e = self.r.entry()
        self.assertEqual({e.assets[d] for d in self.docs(self.rec)}, {I.PLAYBACK})
        self.assertEqual(e.editable_digests, frozenset())
        self.assertTrue(e.has_timing)

    def test_complete_performance_evidence_establishes_complete_song_coverage(self):
        cov = self.r.coverage([self.perf('r1', self.bid)])
        self.assertEqual((cov['state'], cov['unbacked_roles'], cov['covers_editing']), (I.BACKED_UP, (), True))

    def test_a_missing_playback_dependency_is_not_coverage(self):
        for gone in sorted(self.docs(self.rec)):
            cov = self.r.coverage([self.perf('r1', self.bid, drop={gone})])
            self.assertNotEqual(cov['state'], I.BACKED_UP, gone)
            self.assertIn(I.PLAYBACK, cov['unbacked_roles'])
            self.assertIn(I.TIMING, cov['unbacked_roles'])

    def test_retiring_the_pinned_revision_keeps_the_playback_meaning_and_the_coverage(self):
        ev = self.perf('r1', self.bid)
        before = self.r.entry()
        self.r.store.retire('alpha', self.rec.revision_id, mode='rehearsal', authorised=True, idle=True, expected_generation=self.r.gen)
        after = self.r.entry()
        self.assertEqual(after.playback_fp, before.playback_fp)
        self.assertNotEqual(after.editable_fp, before.editable_fp)                 # the full reconstruction state records the retirement
        self.assertEqual(after.editable_digests, frozenset())                      # but a retired PINNED revision is not an editable obligation
        self.assertEqual(self.r.coverage([ev])['state'], I.BACKED_UP)

    def test_a_pinned_only_song_keeps_the_timing_independent_audio_roles(self):
        self.assertEqual(self.r.entry('beta').assets.keys(), self.r.inventory().song('beta').assets.keys())


class EditableObligationTests(Base):
    def setUp(self):
        super().setUp()
        self.rec = self.r.approved('alpha', 0)
        self.bid = self.r.publish(self.r.pin(self.rec))

    def assert_partial(self, cov):
        self.assertEqual(cov['state'], I.PARTLY_BACKED_UP)
        self.assertEqual(set(cov['unbacked_roles']), {I.EDITABLE, I.TIMING})
        self.assertNotIn(I.PLAYBACK, cov['unbacked_roles'])
        self.assertFalse(cov['covers_editing'])

    def test_a_pinned_revision_plus_an_observation(self):
        self.r.observe(1)
        ts = self.r.store.catalog.timing.song('alpha')
        e = self.r.entry()
        self.assertEqual(set(e.editable_digests), self.k(ts.observations[0].digest, *[c.digest for c in ts.candidates]))
        self.assertFalse(set(e.editable_digests) & self.docs(self.rec))
        self.assert_partial(self.r.coverage([self.perf('r1', self.bid)]))

    def test_a_pinned_revision_plus_a_candidate(self):
        self.r.add_candidate(2)
        ts = self.r.store.catalog.timing.song('alpha')
        self.assertEqual(set(self.r.entry().editable_digests), self.k(*[c.digest for c in ts.candidates]))
        self.assertFalse(set(self.r.entry().editable_digests) & self.docs(self.rec))
        self.assert_partial(self.r.coverage([self.perf('r1', self.bid)]))

    def test_a_pinned_revision_plus_a_distinct_unpinned_revision(self):
        other = self.r.approved('alpha', 3)
        e = self.r.entry()
        self.assertEqual(e.editable_digests & self.docs(self.rec), frozenset())
        self.assertTrue(self.docs(other) <= set(e.editable_digests))
        self.assert_partial(self.r.coverage([self.perf('r1', self.bid)]))
        full = TR_full(self.r)
        closure = set(e.assets) | set(e.editable_digests)
        cov = self.r.coverage([self.r.receipt('rf', 'alpha', 'full', closure, self.r.fps('alpha', 'full', full))])
        self.assertEqual((cov['state'], cov['unbacked_roles']), (I.BACKED_UP, ()))

    def test_pinned_and_unpinned_logical_revisions_sharing_bytes_are_independent_obligations(self):
        a = self.r.approved('alpha', 5)                                                     # approved, never pinned
        self.r.store.retire('alpha', a.revision_id, **RET, expected_generation=self.r.gen)
        self.r.store.return_to_revision('alpha', a.revision_id, song_revision_id='r1', **RET, expected_generation=self.r.gen)
        again = self.r.store.catalog.timing.song('alpha').revisions[-1]
        self.assertEqual((again.revision_digest, again.profile_digest), (a.revision_digest, a.profile_digest))
        bid = self.r.publish(self.r.pin(again))                    # pins the NEW logical revision; the retired original is unpinned
        e = self.r.entry()
        self.assertEqual({e.assets[d] for d in self.docs(a)}, {I.PLAYBACK})          # one object, playback precedence
        self.assertTrue(self.docs(a) <= set(e.editable_digests))                      # the unpinned logical revision is its own obligation
        both = RC.ExportTiming({'alpha': TR.TimingSong(revisions=tuple(self.r.store.catalog.timing.song('alpha').revisions))},
                               RC.pins_of(self.r.pb(self.bid).pins + self.r.pb(bid).pins), ())      # the scope holds both logical pins
        ev = self.r.receipt('r1', 'alpha', 'performance', self.r.audio_keys() | self.docs(a) | self.docs(self.rec), self.r.fps('alpha', 'performance', both))
        self.assert_partial(self.r.coverage([ev]))

    def test_a_retired_unpinned_revision_is_an_editable_obligation(self):
        other = self.r.approved('alpha', 4)
        self.r.store.retire('alpha', other.revision_id, **RET, expected_generation=self.r.gen)
        self.assertTrue(self.docs(other) <= set(self.r.entry().editable_digests))
        self.assert_partial(self.r.coverage([self.perf('r1', self.bid)]))

    def test_the_full_fingerprint_still_covers_the_complete_reconstruction_state(self):
        before = self.r.entry().editable_fp
        self.r.store.retire('alpha', self.rec.revision_id, **RET, expected_generation=self.r.gen)
        self.assertNotEqual(self.r.entry().editable_fp, before)


def TR_full(rig):
    return RC.ExportTiming({'alpha': rig.store.catalog.timing.song('alpha')}, RC.pins_of(rig.pb(rig.store.catalog.builds[-1].build_id).pins), ())


class MultipleBuildTests(Base):
    def test_multiple_retained_builds_contribute_distinct_pins_and_one_receipt_must_bind_them_all(self):
        a, b = self.r.approved('alpha', 0), self.r.approved('alpha', 1)
        ba, bb = self.r.publish(self.r.pin(a)), self.r.publish(self.r.pin(b))
        self.reset_working()
        self.assertEqual(self.r.entry().editable_digests, frozenset())
        self.assertNotEqual(self.r.coverage([self.perf('ra', ba)])['state'], I.BACKED_UP)
        both = RC.ExportTiming({'alpha': TR.TimingSong(revisions=tuple(self.r.store.catalog.timing.song('alpha').revisions))},
                               RC.pins_of(self.r.pb(ba).pins + self.r.pb(bb).pins), ())
        closure = self.r.audio_keys() | self.docs(a) | self.docs(b)
        one = self.r.receipt('rboth', 'alpha', 'performance', closure, self.r.fps('alpha', 'performance', both))
        self.assertEqual(self.r.coverage([one])['state'], I.BACKED_UP)


class RankingTests(Base):
    def test_a_receipt_that_covers_playback_is_not_displaced_by_one_with_more_unrelated_digests(self):
        rec = self.r.approved('alpha', 0)
        bid = self.r.publish(self.r.pin(rec))
        self.r.observe(1)
        other = self.r.approved('alpha', 2)
        e = self.r.entry()
        good = self.perf('good', bid)                                                    # covers playback, no editable
        everything = set(e.assets) | set(e.editable_digests)
        full_fps = self.r.fps('alpha', 'full', RC.ExportTiming({'alpha': self.r.store.catalog.timing.song('alpha')},
                                                               RC.pins_of(self.r.pb(bid).pins), ()))
        bigger = self.r.receipt('big', 'alpha', 'full', everything - {self.r.key(rec.profile_digest)}, full_fps)   # more digests, a playback hole
        for order in ((good, bigger), (bigger, good)):
            cov = self.r.coverage(order)
            self.assertEqual(cov['receipt'], 'good')
            self.assertNotIn(I.PLAYBACK, cov['unbacked_roles'])
        self.assertTrue(len(bigger.closure) > len(good.closure))


class TimingIndependentTests(Base):
    def test_v43_coverage_of_a_timing_independent_song_is_preserved(self):
        self.r.observe(0)
        self.r.publish(self.r.pin(self.r.approved('alpha', 1)))
        e = self.r.entry('beta')
        play, full = FP.song_fingerprints(self.r.lib(), 'beta')
        legacy = self.r.receipt('r1', 'beta', 'full', set(e.assets), (play, full))
        cov = self.r.coverage([legacy], song='beta')
        self.assertEqual((cov['state'], cov['unbacked_roles'], cov['covers_editing']), (I.BACKED_UP, (), True))


if __name__ == '__main__':
    unittest.main()
