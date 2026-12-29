"""V4T T5: the timing-aware archive (format 2) end to end on the production path: lowest-compatible-format writing, Performance versus Full
content, coverage scope and capability provenance, restoration into a clean eligible instance, restart, re-export and semantic equivalence,
and the frozen V4.3 reader's refusal. Real temporary stores and archive files, a simulated medium: no hardware evidence."""
import os
import unittest
from dataclasses import replace

from cue.archive import schema as A
from cue.archive import writer as W
from cue.domain import reconstruction as RC
from cue.store.errors import StoreError
from tests import v43rig as V43
from tests.timingarchiverig import ArchRig, strip_seq

V1_KEYS = {'format', 'kind', 'profile', 'export', 'writer', 'scope', 'library', 'songs', 'gains', 'capabilities', 'creative', 'assets',
           'receipt', 'build'}


class Base(unittest.TestCase):
    def setUp(self):
        self.a = ArchRig()
        self.addCleanup(self.a.cleanup)
        self.t, self.st = self.a.t, self.a.st
        self.t.observe(1)
        self.rec = self.t.approved('alpha', 0)
        self.t.add_candidate(5, song='alpha', based_on=self.rec.revision_id, based_digest=self.rec.revision_digest)


class FormatSelectionTests(Base):
    def test_a_full_export_of_a_song_with_timing_is_format_2_with_every_block_and_ordinary_assets(self):
        name, res = self.a.export('full', entity_ids=['alpha'])
        m = self.a.manifest(name)
        self.assertEqual((res['format'], m['format']), (2, 2))
        self.assertEqual(set(m), V1_KEYS | {'timing', 'coverage'})
        self.assertEqual(set(m['capabilities']), {'required', 'stated', 'reserved', 'songs'})   # `songs`: D-T5-5 song-level provenance (empty here)
        self.assertIn('adaptive_timing', m['capabilities']['required'])
        self.assertNotIn('adaptive_timing', m['capabilities']['stated'])          # DERIVED from the dependency, never manufactured as stated
        digests = self.st.catalog.timing.song('alpha').digests()
        self.assertTrue(digests <= set(m['assets']))                              # the documents travel as ordinary content-addressed assets
        self.assertEqual({e for e in os.listdir(self.a.path(name))}, {'manifest.json', 'COMPLETE', 'assets'})
        self.assertEqual(m['timing']['pins'], [])
        self.assertEqual(self.a.marker(name)['format'], 2)

    def test_a_timing_independent_export_from_a_format_2_store_stays_format_1_with_the_v43_key_set(self):
        self.assertIsNotNone(self.st.catalog.timing)                               # the store HAS crossed the boundary
        for profile in ('full', 'performance'):
            name, res = self.a.export(profile, entity_ids=['beta'])
            m = self.a.manifest(name)
            self.assertEqual((res['format'], m['format'], set(m)), (1, 1, V1_KEYS))
            self.assertEqual(set(m['capabilities']), {'required', 'reserved'})
            self.assertEqual(self.a.marker(name)['format'], 1)
        self.assertIsNotNone(self.st.catalog.timing)                               # an archive operation never reverses the transition

    def test_an_opaque_legacy_adaptive_timing_declaration_is_not_timing_content(self):
        from tests.archiverig import audio_library, make_source
        lib, data = audio_library(1)
        src = make_source(lib, data)
        legacy = replace(src, required=('adaptive_timing', 'legacy_cue'))
        self.assertEqual(W.format_of(legacy), A.FORMAT)                              # never reinterpreted; never a reason for format 2
        self.assertEqual(W.format_of(replace(legacy, timing=RC.ExportTiming({}, (), (), None))), A.FORMAT)

    def test_the_writer_cannot_be_made_to_downgrade_timing_content(self):
        name, _ = self.a.export('full', entity_ids=['alpha'])
        doc = self.a.manifest(name)
        doc['format'] = 1                                                           # a format 1 manifest cannot carry the format 2 blocks
        self.a.forge(name, lambda d: d.update(format=1))
        from cue.archive import reader as R
        from cue.archive.schema import ArchiveError
        with self.assertRaises(ArchiveError):
            R.open_archive(self.a.media, name)

    def test_the_frozen_v43_reader_refuses_a_real_format_2_archive_unchanged(self):
        name, _ = self.a.export('full', entity_ids=['alpha'])
        before = V43.tree_hashes(self.a.media)
        out = V43.frozen({'op': 'probe_archive', 'dir': self.a.media, 'name': name})
        self.assertEqual((out['ok'], out['code']), (False, 'ARCHIVE_UNSUPPORTED_FORMAT'))
        self.assertEqual(V43.tree_hashes(self.a.media), before)


class PerformanceVersusFullTests(Base):
    def setUp(self):
        super().setUp()
        self.pinned = self.t.publish(self.t.pin(self.rec))

    def test_a_performance_archive_carries_exactly_the_pinned_revisions_and_no_working_knowledge(self):
        name, res = self.a.export('performance', setlist_id='both', build_id=self.pinned)
        m = self.a.manifest(name)
        self.assertEqual((m['format'], m['coverage']), (2, None))
        t = m['timing']
        self.assertEqual((t['candidates'], t['observations'], t['working']), ([], [], {}))
        self.assertEqual([(p['song_id'], p['revision_id']) for p in t['pins']], [('alpha', self.rec.revision_id)])
        self.assertEqual([p['revision_id'] for p in t['profiles']], [self.rec.revision_id])
        self.assertEqual(m['build']['build_id'], self.pinned)
        self.assertIn('adaptive_timing', m['capabilities']['required'])

    def test_a_performance_archive_pins_the_build_revision_not_the_latest_approved_one(self):
        newer = self.t.approved('alpha', 2)                                       # a newer approved revision exists
        name, _ = self.a.export('performance', setlist_id='both', build_id=self.pinned)
        t = self.a.manifest(name)['timing']
        self.assertEqual([r['revision_id'] for r in t['profiles']], [self.rec.revision_id])
        self.assertNotEqual(newer.revision_id, self.rec.revision_id)

    def test_it_does_not_consult_the_current_editable_setlist_for_an_older_published_performance(self):
        from cue.domain.model import Setlist
        self.st.commit_library(edit=lambda lib, new: lib.with_setlist(Setlist('both', 'AB', ('beta', 'alpha', 'beta'))), expected_generation=self.t.gen)
        name, _ = self.a.export('performance', setlist_id='both', build_id=self.pinned)
        m = self.a.manifest(name)
        self.assertEqual([e[0] for e in m['build']['entries']], ['alpha', 'beta'])         # the setlist AS PUBLISHED, in its published order

    def test_a_full_song_archive_is_never_a_published_performance(self):
        name, _ = self.a.export('full', entity_ids=['alpha'])
        m = self.a.manifest(name)
        self.assertEqual((m['build'], m['timing']['pins']), (None, []))
        self.assertEqual([c['revision_id'] for c in m['coverage']['scope']], [self.rec.revision_id])     # a SCOPE, not a pin
        d = self.a.dest()
        res = self.a.restore(d, name)
        self.assertEqual((res['build'], d.r.store.snapshot().builds), (None, ()))                       # never creates, adopts or activates a build

    def test_the_full_export_of_the_build_carries_pins_and_a_separate_coverage_scope(self):
        name, _ = self.a.export('full', setlist_id='both', build_id=self.pinned)
        m = self.a.manifest(name)
        self.assertEqual(len(m['timing']['pins']), 1)
        self.assertEqual(len(m['coverage']['scope']), 1)
        self.assertEqual(len(m['timing']['observations']), 1)                      # the Full archive keeps the working knowledge too


class RoundTripTests(Base):
    def test_a_full_archive_restores_into_a_clean_eligible_instance_and_survives_restart_and_reexport(self):
        name, _ = self.a.export('full', entity_ids=['alpha'])
        orig = self.a.manifest(name)
        d = self.a.dest()
        res = self.a.restore(d, name)
        self.assertEqual((res['outcome'], res['timing']['restored_songs']), ('restored', ['alpha']))
        self.assertEqual((res['activated'], res['armed'], res['starts_audio'], res['timing']['enabled_timing'], res['timing']['approved'],
                          res['timing']['promoted']), (False,) * 6)
        st = d.restart()
        got = st.catalog.timing.song('alpha')
        want = self.st.catalog.timing.song('alpha')
        self.assertEqual(got.digests(), want.digests())
        self.assertEqual([(r.revision_id, r.index, r.state, r.revision_digest) for r in got.revisions],
                         [(r.revision_id, r.index, r.state, r.revision_digest) for r in want.revisions])
        self.assertEqual((got.current_candidate.digest, dict(got.working)), (want.current_candidate.digest, dict(want.working)))
        self.assertEqual((st.snapshot().active, st.snapshot().previous), (None, None))          # restoration never touches the selection
        # re-export from the restored instance: the same semantic content
        name2, _ = self._export_from(d, 'full', entity_ids=['alpha'])
        again = self.a.manifest(name2)
        self.assertEqual(strip_seq(again['timing']), strip_seq(orig['timing']))
        self.assertEqual(again['coverage'], orig['coverage'])
        self.assertEqual(again['capabilities'], orig['capabilities'])

    @staticmethod
    def _export_from(d, profile, **sel):
        before = set(d.archives())
        plan, tx = d.backup(profile, **sel)
        assert tx['state'] == 'succeeded', tx
        (n,) = sorted(set(d.archives()) - before)
        return n, tx['result']

    def test_a_complete_pinned_performance_restores_as_an_inactive_retained_build_with_its_exact_meaning(self):
        pinned = self.t.publish(self.t.pin(self.rec))
        name, _ = self.a.export('performance', setlist_id='both', build_id=pinned)
        d = self.a.dest()
        res = self.a.restore(d, name)
        self.assertEqual(res['outcome'], 'restored')
        bid = res['build']
        st = d.restart()
        pb = st.published_build(bid)
        self.assertEqual([(p.song_id, p.revision_id, p.revision_digest, p.profile_digest) for p in pb.pins],
                         [('alpha', self.rec.revision_id, self.rec.revision_digest, self.rec.profile_digest)])
        self.assertIn('adaptive_timing', pb.required)
        self.assertEqual((st.snapshot().active, st.snapshot().previous), (None, None))
        self.assertEqual(res['timing']['missing_capabilities'], ['adaptive_timing'])           # reported, never silently substituted
        with self.assertRaises(StoreError):                                                      # and never activated or played
            st.activate(bid, idle=True)
        self.assertEqual(st.snapshot().active, None)
        # re-export of the restored performance: the same pins and records
        name2, _ = self._export_from(d, 'performance', setlist_id='both', build_id=bid)
        again = self.a.manifest(name2)
        self.assertEqual(strip_seq(again['timing']), strip_seq(self.a.manifest(name)['timing']))

    def test_physical_deduplication_survives_while_logical_revisions_stay_distinct(self):
        self.st.retire('alpha', self.rec.revision_id, mode='rehearsal', authorised=True, idle=True, expected_generation=self.t.gen)
        self.st.return_to_revision('alpha', self.rec.revision_id, song_revision_id='r1', mode='rehearsal', authorised=True, idle=True,
                                   expected_generation=self.t.gen)
        revs = self.st.catalog.timing.song('alpha').revisions
        self.assertEqual(len(revs), 2)
        self.assertEqual((revs[0].revision_digest, revs[0].profile_digest), (revs[1].revision_digest, revs[1].profile_digest))
        name, _ = self.a.export('full', entity_ids=['alpha'])
        m = self.a.manifest(name)
        self.assertEqual(len(m['timing']['profiles']), 2)                                         # two logical records
        self.assertEqual(len([d for d in m['assets'] if d == revs[0].revision_digest]), 1)         # one physical asset
        d = self.a.dest()
        self.a.restore(d, name)
        got = d.r.store.catalog.timing.song('alpha')
        self.assertEqual([r.state for r in got.revisions], ['retired', 'approved'])
        self.assertEqual(len({r.revision_id for r in got.revisions}), 2)
        self.assertEqual(sum(1 for o in d.r.store.catalog.objects if o == revs[0].revision_digest), 1)


class CoverageAndProvenanceTests(Base):
    def test_a_full_song_backup_covers_the_playback_scope_of_every_retained_build_that_references_it(self):
        pa = self.t.publish(self.t.pin(self.rec))
        rec2 = self.t.approved('alpha', 3)
        pb = self.t.publish(self.t.pin(rec2))                                                    # a SECOND retained build pins a second revision
        name, _ = self.a.export('full', entity_ids=['alpha', 'beta'])
        m = self.a.manifest(name)
        scope = sorted(c['revision_id'] for c in m['coverage']['scope'])
        self.assertEqual(scope, sorted([self.rec.revision_id, rec2.revision_id]))
        self.assertEqual(m['timing']['pins'], [])                                                 # coverage never invents a build pin
        self.assertEqual(self.a.coverage('alpha')['state'], 'backed_up')                          # complete song-level coverage, from ONE receipt
        self.assertEqual(self.st.snapshot().active, None)
        self.assertEqual(len(self.st.snapshot().builds), 2)                                        # no build was created or adopted
        self.assertTrue(pa != pb)

    def test_a_performance_receipt_of_one_build_does_not_claim_the_scope_of_two(self):
        pa = self.t.publish(self.t.pin(self.rec))
        rec2 = self.t.approved('alpha', 3)
        self.t.publish(self.t.pin(rec2))
        self.a.export('performance', setlist_id='both', build_id=pa)
        self.assertNotEqual(self.a.coverage('alpha')['state'], 'backed_up')                       # two partial receipts are never combined

    def test_stated_and_derived_provenance_are_kept_apart_and_survive_the_round_trip(self):
        name, _ = self.a.export('full', entity_ids=['alpha'])
        m = self.a.manifest(name)
        self.assertEqual((m['capabilities']['stated'], 'adaptive_timing' in m['capabilities']['required']), ([], True))
        d = self.a.dest()
        self.a.restore(d, name)
        name2, _ = self._export_again(d)
        self.assertEqual(self.a.manifest(name2)['capabilities'], m['capabilities'])

    def _export_again(self, d):
        return RoundTripTests._export_from(d, 'full', entity_ids=['alpha'])

    def test_receipt_evidence_authorises_only_what_the_archive_reconstructs(self):
        self.a.export('full', entity_ids=['alpha'])
        self.assertEqual(self.a.coverage('alpha')['state'], 'backed_up')
        self.t.add_candidate(9, song='alpha', based_on=self.rec.revision_id, based_digest=self.rec.revision_digest)     # new working knowledge
        self.assertNotEqual(self.a.coverage('alpha')['state'], 'backed_up')                       # created after the backup: not covered


if __name__ == '__main__':
    unittest.main()
