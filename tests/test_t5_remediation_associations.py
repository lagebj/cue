"""PR 39 remediation F03: a working association is judged by MUSICAL MEANING (the portable structure contract: a cue's ordinal and portable
description in every retained structure), never by whether its cue identifier still exists somewhere in the song. Real stores, real archives
on a simulated medium; no hardware evidence."""
import unittest
from dataclasses import replace

from cue.domain.model import Cue, Draft, Extent, Layer, SongRevision, Termination
from cue.storage import inventory as I
from cue.store import timing_records as TR
from tests.timingarchiverig import ArchRig, make_legacy_associations


class Base(unittest.TestCase):
    def setUp(self):
        self.a = ArchRig()
        self.addCleanup(self.a.cleanup)
        self.t, self.st = self.a.t, self.a.st
        self.t.observe(1)
        self.rec = self.t.approved('alpha', 0)
        self.t.add_candidate(5, song='alpha')                                   # a current candidate with working p0 -> null, p1 -> c1, p2 -> c2
        make_legacy_associations(self.st)                                       # F03 judges associations that recorded no context (pre D-T5-6 state)

    @property
    def lib(self):
        return self.st.catalog.library

    def cues(self):
        return list(self.lib.song('alpha').revisions[0].cues)

    def edit(self, fn):
        def edit(lib, new):
            s = lib.song('alpha')
            return replace(lib, songs=tuple(fn(s) if x.song_id == 'alpha' else x for x in lib.songs))
        self.st.commit_library(edit=edit, expected_generation=self.t.gen)

    def draft(self, cues):
        self.edit(lambda s: replace(s, draft=Draft('r1', tuple(cues))))

    def state(self, st=None, lib=None):
        st = st or self.st
        lib = lib or st.catalog.library
        return TR.association_status(st.catalog.timing.song('alpha'), lib.song('alpha'), lib)

    def rows(self, plan):
        return {r['song']: r for r in plan['songs']}

    def full(self, *ids):
        return self.a.export('full', entity_ids=list(ids or ['alpha', 'beta']))[0]


class MeaningTests(Base):
    def test_the_review_reproduction_reordered_cues_with_retained_ids_are_not_current(self):
        c1, c2 = self.cues()
        self.assertEqual(self.state()['state'], 'current')                                       # control: unchanged
        self.draft([c2, c1])                                                                      # the musical order is reversed, both ids retained
        st = self.state()
        self.assertEqual((st['state'], st['active']), ('unreconstructable', False))
        self.assertEqual(sorted(st['ambiguous']), ['p1', 'p2'])

    def test_a_cue_moved_within_the_song_keeps_its_id_but_not_its_meaning(self):
        c1, c2 = self.cues()
        extra = Cue('alpha-x', 'x', Termination.LEGACY, c1.layers[:1] and (Layer('alpha-xl', c1.layers[0].asset_id, 'A', Extent.FINITE),))
        self.draft([extra, c1, c2])                                                               # both ordinals shifted
        self.assertEqual(self.state()['state'], 'unreconstructable')

    def test_a_cue_whose_relevant_musical_structure_changed_is_not_current(self):
        c1, c2 = self.cues()
        other = replace(c2, layers=tuple(replace(l, bus='B') for l in c2.layers))                # same identity, different routing
        self.draft([c1, other])
        st = self.state()
        self.assertEqual((st['state'], st['ambiguous']), ('unreconstructable', ['p2']))

    def test_an_appended_cue_does_not_change_the_meaning_of_the_others(self):
        c1, c2 = self.cues()
        extra = Cue('alpha-x', 'x', Termination.LEGACY, (Layer('alpha-xl', c1.layers[0].asset_id, 'A', Extent.FINITE),))
        self.draft([c1, c2, extra])
        self.assertEqual(self.state()['state'], 'current')                                       # a genuinely current association

    def test_a_cue_deleted_from_the_current_structure_is_historical_and_reconstructable(self):
        c1, _ = self.cues()
        self.draft([c1])
        st = self.state()
        self.assertEqual((st['state'], st['stale'], st['active']), ('stale', ['p2'], False))

    def test_a_cue_retained_only_in_an_older_published_revision_is_historical(self):
        c1, c2 = self.cues()
        self.edit(lambda s: replace(s, revisions=s.revisions + (SongRevision('alpha-r2', (c1,)),)))
        st = self.state()
        self.assertEqual((st['state'], st['stale']), ('stale', ['p2']))

    def test_a_cue_in_no_retained_structure_has_no_reconstructable_context(self):
        c1, c2 = self.cues()
        self.draft([c1])
        ts = self.st.catalog.timing.song('alpha')
        forged = replace(ts, working={**dict(ts.working), 'p1': 'nowhere-cue'})
        self.assertEqual(TR.association_status(forged, self.lib.song('alpha'), self.lib)['state'], 'unreconstructable')


class ProductionPathTests(Base):
    def benign_draft(self):
        c1, c2 = self.cues()
        extra = Cue('alpha-x', 'x', Termination.LEGACY, (Layer('alpha-xl', c1.layers[0].asset_id, 'A', Extent.FINITE),))
        self.draft([c1, c2, extra])

    def ambiguous_archive(self, *ids):
        """A VALID archive (as an older or damaged source could have produced) whose draft reorders the cues of the published revision: the
        association's cue identities exist, the musical meaning is ambiguous."""
        self.benign_draft()
        name = self.full(*ids)

        def swap(doc):
            cues = {c['id']: c for c in next(x for x in doc['library']['songs'] if x['id'] == 'alpha')['draft']['cues']}
            cues['alpha-c1']['position'], cues['alpha-c2']['position'] = 2, 1
        self.a.forge(name, swap)
        return name

    def test_the_source_is_refused_before_anything_is_written_when_its_association_cannot_be_reconstructed(self):
        c1, c2 = self.cues()
        self.draft([c2, c1])
        before = set(self.a.life.archives())
        with self.assertRaises(Exception) as cm:
            self.a.life.service.plan_backup('full', self.a.life.media_id, entity_ids=['alpha'])
        self.assertEqual(getattr(cm.exception, 'detail', {}).get('reason'), 'TIMING_ASSOCIATION_UNRECONSTRUCTABLE')
        self.assertEqual(set(self.a.life.archives()), before)                                    # nothing written, no receipt claims it
        self.assertFalse(self.st.snapshot().receipts)

    def test_planning_refuses_the_ambiguous_song_as_a_unit_and_independent_songs_follow_the_plan(self):
        name = self.ambiguous_archive()
        d = self.a.dest()
        plan = self.a.plan(d, name)
        rows = self.rows(plan)
        self.assertEqual((rows['alpha']['action'], rows['alpha']['reason'], rows['beta']['action']),
                         ('skip', 'TIMING_ASSOCIATION_UNRECONSTRUCTABLE', 'restore'))
        self.assertEqual(plan['timing']['historical_associations'], [])                         # nothing is called "historical" that is not known to be
        res = self.a.restore(d, name)
        self.assertEqual([x['local'] for x in res['restored']], ['beta'])
        self.assertIsNone(d.r.store.catalog.timing.songs.get('alpha'))

    def test_coverage_never_credits_a_full_archive_the_restore_refuses(self):
        inv_song = I.SongEntry('s', 's', 1, {'sha256:aa': I.PLAYBACK}, playback_fp='p', editable_fp='e', association_unreconstructable=True)
        rc = I.Receipt('r', {'s': 1}, 'full', 'verified', frozenset({'sha256:aa'}), fps={'s': ('p', 'e')})
        inv = I.Inventory(1, {'sha256:aa': I.StoredAsset('sha256:aa', 1, 'imported')}, (inv_song,), (), (), (rc,))
        cov = I.coverage(inv, inv_song)
        self.assertEqual((cov['state'], cov['receipt'], cov['unrecoverable']), (I.NOT_BACKED_UP, None, True))
        ok = I.coverage(replace(inv, receipts=(replace(rc, profile='performance', fps={'s': ('p', None)}),)), inv_song)
        self.assertEqual(ok['receipt'], 'r')                                                      # a Performance archive carries no working association

    def test_a_current_association_is_restored_and_survives_copy_remapping_restart_and_reexport(self):
        name = self.full('alpha')
        d = self.a.dest()
        self.a.restore(d, name)
        res = self.a.restore(d, name)                                                             # a conflict copy: cue identities are remapped
        loc = res['restored'][0]['local']
        self.assertNotEqual(loc, 'alpha')
        self.assertEqual(self.state(d.r.store)['state'], 'current')
        self.assertEqual(TR.association_status(d.r.store.catalog.timing.song(loc), d.r.store.catalog.library.song(loc),
                                               d.r.store.catalog.library)['state'], 'current')
        d.restart()
        before = set(d.archives())
        _, tx = d.backup('full', entity_ids=[loc])
        self.assertTrue(tx['result']['ok'], tx)
        (again,) = set(d.archives()) - before
        d2 = self.a.dest()
        d2.service.plan_restore(d2.media_id, again)

    def test_a_stale_association_in_a_copy_stays_stale_and_inactive(self):
        c1, _ = self.cues()
        self.draft([c1])
        name = self.full('alpha')
        d = self.a.dest()
        self.a.restore(d, name)
        res = self.a.restore(d, name)
        loc = res['restored'][0]['local']
        lib = d.r.store.catalog.library
        st = TR.association_status(d.r.store.catalog.timing.song(loc), lib.song(loc), lib)
        self.assertEqual((st['state'], st['active']), ('stale', False))
        self.assertEqual(len(d.r.store.catalog.timing.song(loc).revisions), 1)                   # nothing was approved or adopted
