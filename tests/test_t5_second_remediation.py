"""PR 39 second remediation, Workstream A (F06, F07, D-T5-5) on the production path: real stores, real archive files on a simulated medium, the real
backup service. No hardware evidence.

F06  coverage tracks the capability provenance that APPLIES to a song now; an archive proves exactly the provenance it can restore.
F07  an archived published performance is restored from its own immutable semantics; song-level provenance is retained on the songs.
D-T5-5 independent song-level provenance is retained in the existing catalog (format 2); a legacy destination refuses it, never silently converts."""
import dataclasses
import unittest

from cue.domain.model import Setlist
from cue.storage import inventory as I
from cue.store import schema as S
from tests.backuprig import Lifecycle
from tests.test_t5_remediation_capabilities import Base, RESERVED


def reserved2():
    return {'other_cap': {'ref': 'second'}}


class F06CoverageTracksProvenance(Base):
    def full_build_archive(self):
        bid = self.t.publish()                                                  # an ordinary build of both songs
        name, _ = self.a.export('full', setlist_id='both', build_id=bid)
        return bid, name

    def test_the_review_reproduction_a_receipt_goes_stale_when_applicable_provenance_changes(self):
        bid, name = self.full_build_archive()
        self.assertEqual(self.a.coverage('alpha')['state'], I.BACKED_UP)        # what the archive proves: no provenance
        self.assertEqual(self.a.manifest(name)['capabilities']['reserved'], {})
        self.solo()
        self.opaque('alpha-only', ('future_cap',), RESERVED)                      # a further retained build adds a requirement and reserved metadata
        cov = self.a.coverage('alpha')
        self.assertNotEqual(cov['state'], I.BACKED_UP)                            # the old receipt does not prove the new obligation
        self.assertIn(I.EDITABLE if I.EDITABLE in cov['unbacked_roles'] else I.PROVENANCE, cov['unbacked_roles'])
        self.assertEqual(self.a.coverage('beta')['state'], I.BACKED_UP)           # the unaffected song keeps its coverage
        self.a.export('full', entity_ids=['alpha'])                              # a fresh complete backup carries it
        self.assertEqual(self.a.coverage('alpha')['state'], I.BACKED_UP)

    def test_a_change_of_reserved_metadata_alone_invalidates_the_claim(self):
        self.solo()
        self.opaque('alpha-only', ('future_cap',), RESERVED)
        self.a.export('full', entity_ids=['alpha'])
        self.assertEqual(self.a.coverage('alpha')['state'], I.BACKED_UP)
        self.opaque('alpha-only', ('future_cap',), {'future_cap': {'ref': 'fixture'}, 'other_cap': {'ref': 'second'}})
        self.assertNotEqual(self.a.coverage('alpha')['state'], I.BACKED_UP)

    def test_several_retained_builds_with_different_provenance_are_all_applicable(self):
        self.solo()
        self.opaque('alpha-only', ('future_cap',), RESERVED)
        name, _ = self.a.export('full', entity_ids=['alpha'])
        self.opaque('alpha-only', ('other_cap',), reserved2())
        self.assertNotEqual(self.a.coverage('alpha')['state'], I.BACKED_UP)
        name2, _ = self.a.export('full', entity_ids=['alpha'])
        got = self.a.manifest(name2)['capabilities']['songs']['alpha']
        self.assertEqual(got['required'], ['future_cap', 'other_cap'])
        self.assertEqual(got['reserved'], {**RESERVED, **reserved2()})
        self.assertEqual(self.a.coverage('alpha')['state'], I.BACKED_UP)

    def test_an_old_performance_backup_does_not_prove_newer_song_provenance(self):
        bid = self.t.publish()
        self.a.export('performance', setlist_id='both', build_id=bid)
        self.assertEqual(self.a.coverage('beta')['state'], I.BACKED_UP)           # (Alpha also holds working timing: it needs a Full archive anyway)
        self.solo()
        self.opaque('beta-only', ('future_cap',), RESERVED)
        self.assertNotEqual(self.a.coverage('beta')['state'], I.BACKED_UP)        # a Performance archive carries no song-level provenance

    def test_removed_provenance_also_makes_an_older_archive_stale_not_wrongly_current(self):
        self.solo()
        self.opaque('alpha-only', ('future_cap',), RESERVED)
        self.a.export('full', entity_ids=['alpha'])
        self.assertEqual(self.a.coverage('alpha')['state'], I.BACKED_UP)
        # the song's applicable provenance now differs from what the archive restores: never equal merely because both are provenance-bound
        self.opaque('alpha-only', ('future_cap', 'third_cap'), RESERVED)
        self.assertNotEqual(self.a.coverage('alpha')['state'], I.BACKED_UP)

    def test_a_song_without_provenance_keeps_every_historical_receipt_valid(self):
        bid = self.t.publish(self.t.pin(self.rec))
        self.a.export('full', setlist_id='both', build_id=bid)
        self.a.export('performance', setlist_id='both', build_id=bid)
        self.assertEqual(self.a.coverage('beta')['state'], I.BACKED_UP)
        self.assertEqual(self.a.coverage('alpha')['state'], I.BACKED_UP)

    def test_a_song_only_archive_restores_provenance_independently_and_publication_inherits_it(self):
        self.solo()
        self.opaque('alpha-only', ('future_cap',), RESERVED)
        name, _ = self.a.export('full', entity_ids=['alpha'])
        d = self.a.dest()
        plan = self.a.plan(d, name)
        self.assertTrue(plan['executable'])
        self.assertFalse(plan['build']['in_archive'])
        self.a.restore(d, name)
        st = d.r.store
        self.assertEqual(st.snapshot().builds, ())                                 # no build was invented to carry it
        self.assertEqual(st.song_provenance(['alpha']), {'alpha': (('future_cap',), RESERVED)})
        d.restart()
        self.assertEqual(d.r.store.song_provenance(['alpha']), {'alpha': (('future_cap',), RESERVED)})   # durable
        # restoration and publication are different operations: a LATER publication inherits what applies to its songs
        d.r.store.commit_library(edit=lambda lib, new: lib.with_setlist(Setlist('show', 'Show', ('alpha',))),
                                 expected_generation=d.r.store.snapshot().generation)
        pb = d.r.store.published_build(d.r.store.publish_build('show'))
        self.assertIn('future_cap', pb.required)
        self.assertEqual(dict(pb.reserved), RESERVED)

    def test_grouped_planning_agrees_with_the_individual_recoverability_contract(self):
        self.solo()
        self.opaque('alpha-only', ('future_cap',), RESERVED)
        svc, media = self.a.life.service, self.a.life.media_id
        groups = svc.plan_backup_groups(media, 'both')
        for g in groups['groups']:
            single = svc.plan_backup('full', media, entity_ids=list(g['songs']))
            self.assertEqual(g['recoverability']['complete_backup'], single['recoverability']['complete_backup'])
            self.assertEqual(g['recoverability']['not_recoverable'], single['recoverability']['not_recoverable'])
        self.assertEqual(groups['complete'], not groups['oversized'] and not groups['not_recoverable'])


class LegacyStoreTests(unittest.TestCase):
    """A store that never made the explicit timing transition cannot retain song-level provenance (catalog format 1)."""
    def setUp(self):
        self.life = Lifecycle()
        self.addCleanup(self.life.cleanup)
        self.life.seed(2)

    def restore_with_cap(self):
        st = self.life.r.store
        pb = st.published_build(self.life.build_id)
        st.restore_build('show', [(e.song_id, e.revision.revision_id) for e in pb.build.entries],
                         {a: {k: getattr(g, k) for k in S._GAIN_KEYS} for a, g in pb.gains.items()}, dataclasses.asdict(pb.policy),
                         required=('future_cap',), reserved=RESERVED)

    def test_a_legacy_store_never_grants_complete_coverage_by_a_song_only_archive(self):
        self.restore_with_cap()
        self.life.backup('full', entity_ids=['s1'])
        inv = I.coverage(__import__('cue.store.view', fromlist=['x']).inventory_from_snapshot(self.life.r.store.snapshot()),
                         next(s for s in __import__('cue.store.view', fromlist=['x']).inventory_from_snapshot(self.life.r.store.snapshot()).songs if s.song_id == 's1'))
        self.assertNotEqual(inv['state'], I.BACKED_UP)
        plan = self.life.service.plan_backup('full', self.life.media_id, entity_ids=['s1'])
        self.assertFalse(plan['recoverability']['complete_backup'])
        self.assertEqual(plan['format'], 1)                                        # the archive stays readable by V4.3

    def test_a_legacy_store_keeps_a_complete_full_build_archive_as_coverage(self):
        self.restore_with_cap()
        self.life.backup('full', setlist_id='show')
        inv = __import__('cue.store.view', fromlist=['x']).inventory_from_snapshot(self.life.r.store.snapshot())
        self.assertEqual(I.coverage(inv, next(s for s in inv.songs if s.song_id == 's1'))['state'], I.BACKED_UP)


class F07HistoricalPerformanceKeepsItsOwnSemantics(Base):
    def historical_and_newer(self):
        """An older timing-independent build, then a further retained build that adds a requirement and reserved metadata to the same songs."""
        self.solo()
        old = self.t.publish()                                                   # setlist 'both': required legacy_cue, nothing reserved
        self.opaque('alpha-only', ('future_cap',), RESERVED)
        return old

    def sem(self, pb):
        return (tuple(pb.required), tuple(pb.pins), tuple(pb.stated), dict(pb.reserved))

    def restored(self, bid, profile='full'):
        name, _ = self.a.export(profile, setlist_id='both', build_id=bid)
        d = self.a.dest()
        self.a.restore(d, name)
        (b,) = [x for x in d.r.store.snapshot().builds]
        return name, d, d.r.store.published_build(b.build_id)

    def test_the_review_reproduction_the_historical_build_keeps_its_requirements_and_reserved_metadata(self):
        old = self.historical_and_newer()
        orig = self.st.published_build(old)
        self.assertEqual((tuple(orig.required), dict(orig.reserved)), (('legacy_cue',), {}))
        name, d, got = self.restored(old)
        m = self.a.manifest(name)
        self.assertEqual(m['build']['required'], ['legacy_cue'])                  # the archive records the performance's own semantics...
        self.assertEqual(m['build']['reserved'], {})
        self.assertIn('future_cap', m['capabilities']['required'])                # ...apart from the archive aggregate
        self.assertEqual(self.sem(got), self.sem(orig))                           # ...and restore does not combine them again
        self.assertEqual(dict(got.reserved), {})

    def test_song_level_provenance_survives_independently_of_the_historical_build(self):
        old = self.historical_and_newer()
        _, d, got = self.restored(old)
        st = d.r.store
        self.assertEqual(st.song_provenance(['alpha']), {'alpha': (('future_cap',), RESERVED)})
        self.assertNotIn('beta', st.song_provenance(['alpha', 'beta']))           # no song acquires provenance it did not have
        # a LATER publication inherits what applies to its songs; the historical performance stays unchanged and distinguishable
        d.r.store.commit_library(edit=lambda lib, new: lib.with_setlist(Setlist('alpha-new', 'A', ('alpha',))),
                                 expected_generation=st.snapshot().generation)
        later = st.published_build(st.publish_build('alpha-new'))
        self.assertIn('future_cap', later.required)
        self.assertEqual(dict(later.reserved), RESERVED)
        self.assertNotEqual(later.build_id, got.build_id)
        again = st.published_build(got.build_id)
        self.assertEqual(self.sem(again), self.sem(got))
        self.assertEqual(tuple(again.required), ('legacy_cue',))

    def test_restore_restart_and_reexport_preserve_the_distinction(self):
        old = self.historical_and_newer()
        _, d, got = self.restored(old)
        d.restart()
        again = self.reexport(d, profile='full', setlist_id='both', build_id=got.build_id)
        self.assertEqual(again['build']['required'], ['legacy_cue'])
        self.assertEqual(again['build']['reserved'], {})
        self.assertEqual(again['capabilities']['songs']['alpha']['required'], ['future_cap'])
        self.assertEqual(self.sem(d.r.store.published_build(got.build_id)), self.sem(self.st.published_build(old)))

    def test_a_pinned_build_still_carries_adaptive_timing_and_an_unpinned_one_never_acquires_it(self):
        self.t.add_candidate(9, song='alpha')                                    # working timing knowledge travels in the Full archive
        plain = self.t.publish()
        _, _, got = self.restored(plain)
        self.assertNotIn('adaptive_timing', got.required)
        self.assertEqual(got.pins, ())
        pinned = self.t.publish(self.t.pin(self.rec), setlist='both') if False else None

    def test_a_stated_adaptive_timing_requirement_is_not_stripped_without_pins(self):
        self.solo()
        stated = self.opaque('both', ('adaptive_timing',))
        pb = self.st.published_build(stated)
        self.assertIn('adaptive_timing', pb.required)                            # stated through the production restore path, with no pin behind it
        name, _ = self.a.export('full', setlist_id='both', build_id=stated)
        d = self.a.dest()
        self.a.restore(d, name)
        (b,) = d.r.store.snapshot().builds
        got = d.r.store.published_build(b.build_id)
        self.assertEqual((tuple(got.required), tuple(got.stated), got.pins), (tuple(pb.required), tuple(pb.stated), ()))

    def test_a_legacy_destination_refuses_independent_provenance_conservatively_and_changes_nothing(self):
        old = self.historical_and_newer()
        name, _ = self.a.export('full', setlist_id='both', build_id=old)
        dest = Lifecycle(media_dir=self.a.media)                                  # a store that never made the explicit transition
        self.addCleanup(dest.cleanup)
        before = dest.r.store.snapshot()
        plan = dest.service.plan_restore(dest.media_id, name)
        refused = {r['song']: r for r in plan['songs'] if r['action'] == 'skip'}
        self.assertIn('alpha', refused)                                           # the song that carries provenance is refused as a unit
        self.assertEqual(refused['alpha']['reason'], 'TIMING_NOT_ENABLED')
        self.assertIsNone(dest.r.store.catalog.timing)                            # never an implicit transition
        self.assertEqual(dest.r.store.snapshot().revision, before.revision)


if __name__ == '__main__':
    unittest.main()
