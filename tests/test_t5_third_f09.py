"""PR 39 third remediation F09 / D-T5-7: the immutable semantics of an approved published performance take precedence over archive format selection.

A Performance export of a historical build carries exactly that build's own required, stated and reserved capability semantics, however many newer
retained builds add provenance to the same songs. Everything runs through the real store, archive writer, reader and restore path."""
import unittest

from cue.domain.model import Setlist
from tests.test_t5_remediation_capabilities import Base, RESERVED

OTHER = {'other_cap': {'ref': 'fixture-2'}}


class F09(Base):
    def historical_and_newer(self, newer_setlist='alpha-only', required=('future_cap',), reserved=RESERVED):
        self.solo()
        old = self.t.publish()                                                   # setlist 'both': required legacy_cue, nothing reserved
        self.opaque(newer_setlist, required, reserved)
        return old

    def restored(self, bid, profile, dest_timing=False, setlist_id='both'):
        name, _ = self.a.export(profile, setlist_id=setlist_id, build_id=bid)
        d = self.a.dest(enable=dest_timing)
        self.a.restore(d, name)
        (b,) = d.r.store.snapshot().builds
        return name, d, d.r.store.published_build(b.build_id)

    def test_the_review_reproduction_a_historical_performance_export_keeps_its_own_semantics(self):
        old = self.historical_and_newer()
        orig = self.st.published_build(old)
        name, d, got = self.restored(old, 'performance')
        m = self.a.manifest(name)
        self.assertEqual(m['format'], 1)                                                   # representable faithfully: byte-for-byte V4.3 format 1
        self.assertEqual((m['capabilities']['required'], m['capabilities']['reserved']), (['legacy_cue'], {}))
        self.assertEqual(self.sem(got), self.sem(orig))
        self.assertEqual(dict(got.reserved), {})

    def test_reserved_metadata_alone_is_not_inherited_either(self):
        old = self.historical_and_newer(required=(), reserved=OTHER)
        _, _, got = self.restored(old, 'performance')
        self.assertEqual((tuple(got.required), dict(got.reserved)), (('legacy_cue',), {}))

    def test_provenance_affecting_one_song_does_not_touch_the_build_of_two_songs(self):
        old = self.historical_and_newer('beta-only')
        orig = self.st.published_build(old)
        _, d, got = self.restored(old, 'performance')
        self.assertEqual(self.sem(got), self.sem(orig))
        self.assertEqual(d.r.store.song_provenance(['alpha', 'beta']), {})               # a Performance archive carries no song-level provenance

    def test_a_pinned_historical_build_keeps_its_pins_stated_capabilities_and_reserved_metadata(self):
        old = self.pinned_with_cap()                                                     # states future_cap, reserved, pinned timing
        self.opaque('alpha-only', ('newer_cap',), OTHER)                                  # a newer retained build adds more to the same songs
        orig = self.st.published_build(old)
        name, d, got = self.restored(old, 'performance', dest_timing=True)
        m = self.a.manifest(name)
        self.assertEqual(m['format'], 2)                                                  # pins need the timing-aware representation
        self.assertEqual(self.sem(got), self.sem(orig))
        self.assertEqual(dict(got.gains), dict(orig.gains))
        self.assertEqual(got.policy, orig.policy)
        self.assertNotIn('newer_cap', got.required)

    def test_full_and_performance_exports_of_the_same_historical_build_agree_on_the_build(self):
        old = self.historical_and_newer()
        orig = self.st.published_build(old)
        _, _, perf = self.restored(old, 'performance')
        _, _, full = self.restored(old, 'full', dest_timing=True)
        self.assertEqual(self.sem(perf), self.sem(orig))
        self.assertEqual(self.sem(full), self.sem(orig))

    def test_restore_restart_and_reexport_keep_the_semantics_exact(self):
        old = self.historical_and_newer()
        orig = self.st.published_build(old)
        _, d, got = self.restored(old, 'performance')
        again = self.reexport(d, profile='performance', setlist_id='both')
        self.assertEqual((again['capabilities']['required'], again['capabilities']['reserved']), (['legacy_cue'], {}))
        self.assertEqual(again['format'], 1)
        self.assertEqual(self.sem(d.r.store.published_build(got.build_id)), self.sem(orig))

    def test_a_full_export_of_a_historical_build_from_a_legacy_store_is_refused_not_merged(self):
        from tests.test_backup_restore_atomicity import RestoreFixture
        fx = RestoreFixture('setUp')
        fx.setUp()
        self.addCleanup(fx.doCleanups)
        import cue.backup.service as S
        with self.assertRaises(S.ServiceError) as e:
            fx.src.service.plan_backup('full', fx.src.media_id, setlist_id='show', build_id=fx.bid)
        self.assertEqual(e.exception.code, S.PERFORMANCE_SEMANTICS_UNREPRESENTABLE)
        before = set(fx.src.archives())
        self.assertEqual(set(fx.src.archives()), before)                                  # nothing was written


if __name__ == '__main__':
    unittest.main()
