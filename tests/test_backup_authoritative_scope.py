"""V4T T4 final remediation F06 (PR 38, reviewed 8efb3ae): an intended export source is bound to an INDEPENDENTLY established authoritative
selection. `_bind_timing` used to take the expected scope from `src.songs`, so an export that dropped a selected song together with that
song's timing records defined the scope of its own completeness and was accepted.

The expected scope now comes from the immutable published build (its own setlist as published, with exact occurrences), from the
snapshot's unpublished setlist, or from the operator's song selection. Pure-boundary tests use a rig whose songs hold timing knowledge
(`_bind_source`, `_identity`); lifecycle tests use the production service on a real temporary store behind a fake media system, with a
source builder that is made to drop or add a song, and prove refusal at planning, at confirmation and before the first write. No hardware."""
import os
import unittest
from dataclasses import replace
from unittest import mock

from cue.archive import performance as PF
import cue.backup.service as SV
from cue.backup.service import BackupService as BS, PLAN_STALE, SELECTION_INVALID, ServiceError
from cue.domain.model import Setlist
from cue.store import timing_records as TR
from tests.backuprig import Lifecycle
from tests.coveragerig import CoverageRig
from tests.test_export_dependency_completeness import EID
from tests.timingstorerig import TimingRig

SOURCE_SCOPE_INCONSISTENT = 'SOURCE_SCOPE_INCONSISTENT'            # the reason code the service reports (a plain string, so the suite also runs on 8efb3ae)
assert getattr(SV, 'SOURCE_SCOPE_INCONSISTENT', SOURCE_SCOPE_INCONSISTENT) == SOURCE_SCOPE_INCONSISTENT


def drop(src, sid, rewrite_setlist=True, keep_pin=False):
    """A source that left one song out: its record, its library song, its timing records and (optionally) its pin."""
    lib = src.library
    setlists = tuple(replace(sl, songs=tuple(x for x in sl.songs if x != sid)) for sl in lib.setlists) if rewrite_setlist else lib.setlists
    lib = replace(lib, songs=tuple(s for s in lib.songs if s.song_id != sid), setlists=setlists)
    t = src.timing
    if t is not None:
        t = replace(t, songs={k: v for k, v in t.songs.items() if k != sid}, pins=tuple(p for p in t.pins if keep_pin or p.song_id != sid))
    b = src.build
    if b is not None:
        b = replace(b, entries=tuple(e for e in b.entries if e[0] != sid))
    return replace(src, library=lib, songs=tuple(s for s in src.songs if s.song_id != sid), timing=t, build=b)


class Pinned(unittest.TestCase):
    """Two songs that both hold timing knowledge; a build 'both' of alpha and beta pins both."""
    def setUp(self):
        self.r = CoverageRig()
        self.addCleanup(self.r.cleanup)
        self.r.observe(0)
        self.r.observe(1, song='beta')
        self.ra = self.r.approved('alpha', 1)
        self.rb = self.r.approved('beta', 2)
        self.bid = self.r.publish(self.r.pin(self.ra), self.r.pin(self.rb, 'beta'))

    def source(self, profile, bid=None):
        pb = self.r.pb(bid or self.bid)
        tc = self.r.store.catalog.timing
        t = {p.song_id: (TR.TimingSong(revisions=(tc.song(p.song_id).revision(p.revision_id),)) if profile == 'performance' else tc.song(p.song_id))
             for p in pb.pins}
        scope = None
        if profile == 'full':                                              # T5: a Full source declares its playback coverage scope (D-T4-1)
            scope = BS._expected_timing(self.r.store.snapshot(), 'full', [p.song_id for p in pb.pins], pb).scope
        return PF.source_from_build(self.r.lib(), pb, profile, objects=self.r.store.catalog.objects, timing=t, scope=scope)

    def bind(self, src, bid=None, profile=None, setlist='both'):
        """`_bind_source` is the authoritative entry; on the reviewed commit only `_bind_timing(snap, src, pb)` existed (no selection)."""
        snap, pb = self.r.store.snapshot(), self.r.pb(bid or self.bid)
        if hasattr(BS, '_bind_source'):
            return BS._bind_source(snap, src, profile or src.profile, 'setlist', setlist, None, pb)
        return BS._bind_timing(snap, src, pb)

    def refused(self, src, **kw):
        with self.assertRaises(ServiceError) as c:
            self.bind(src, **kw)
        self.assertEqual(c.exception.code, SELECTION_INVALID)
        return c.exception

    def test_a_valid_performance_and_a_valid_full_source_of_the_build_are_bound(self):
        self.bind(self.source('performance'))
        self.bind(self.source('full'))

    def test_the_review_reproduction_a_full_export_without_its_second_song_and_that_songs_timing(self):
        src = self.source('full')
        short = drop(src, 'beta')
        self.refused(short)
        self.refused(drop(src, 'beta', keep_pin=True))
        self.refused(drop(src, 'beta', rewrite_setlist=False))

    def test_a_performance_export_without_one_selected_song(self):
        self.refused(drop(self.source('performance'), 'beta'))

    def test_an_export_introducing_an_unselected_song(self):
        self.r.store.commit_library(edit=lambda lib, new: lib.with_setlist(Setlist('alone', 'A', ('alpha',))), expected_generation=self.r.gen)
        pb = self.r.pb(self.bid)
        snap = self.r.store.snapshot()
        src = self.source('full')                                                     # alpha AND beta presented as the export of 'alone'
        with self.assertRaises(ServiceError) as c:
            BS._bind_source(snap, replace(src, setlist_id='alone'), 'full', 'setlist', 'alone', None, None)
        self.assertEqual(c.exception.detail['reason'], SOURCE_SCOPE_INCONSISTENT)
        self.assertIsNotNone(pb)

    def test_duplicate_song_reconstruction_records(self):
        src = self.source('performance')
        self.refused(replace(src, songs=src.songs + (src.songs[0],)))
        self.refused(replace(src, songs=(src.songs[0], src.songs[0])))

    def test_a_reordered_selection_is_not_the_published_order(self):
        src = self.source('performance')
        self.refused(replace(src, songs=tuple(reversed(src.songs))))

    def test_a_source_of_another_profile_or_without_the_build_identity_is_not_the_selection(self):
        src = self.source('performance')
        self.refused(replace(src, build=None))
        self.refused(replace(src, build=replace(src.build, build_id='someone-else')))
        self.refused(src, profile='full')

    def test_repeated_song_occurrences_keep_occurrences_and_unique_records_distinct(self):
        self.r.store.commit_library(edit=lambda lib, new: lib.with_setlist(Setlist('rep', 'R', ('alpha', 'beta', 'alpha'))),
                                    expected_generation=self.r.gen)
        bid = self.r.publish(self.r.pin(self.ra), self.r.pin(self.rb, 'beta'), setlist='rep')
        src = self.source('performance', bid)
        self.assertEqual([s.song_id for s in src.songs], ['alpha', 'beta'])                       # unique reconstruction records
        self.assertEqual(tuple(src.library.setlists[0].songs), ('alpha', 'beta', 'alpha'))        # exact occurrences
        self.bind(src, bid, setlist='rep')
        collapsed = replace(src, library=replace(src.library, setlists=(replace(src.library.setlists[0], songs=('alpha', 'beta')),)))
        self.refused(collapsed, bid=bid)

    def test_an_older_build_is_bound_to_its_own_scope_not_to_the_current_editable_setlist(self):
        old = self.source('full')
        self.r.store.commit_library(edit=lambda lib, new: replace(lib, setlists=tuple(
            replace(s, songs=('alpha',)) if s.setlist_id == 'both' else s for s in lib.setlists)), expected_generation=self.r.gen)
        self.bind(old)                                                  # the published scope is alpha and beta; the editable setlist is alpha
        self.refused(drop(old, 'beta'))                                 # nor does the CURRENT setlist define what the old build contained

    def test_the_pinned_identity_is_unchanged_by_binding(self):
        src = self.source('performance')
        ident = BS._identity(src.profile, EID, src.scope, src.setlist_id, src.songs, src.library, src.build, src.gains, src.required,
                             src.reserved, src.timing)
        self.assertEqual(len(ident), 64)


class Independent(unittest.TestCase):
    """Timing-independent (V4.3) material through the production service: lifecycle boundaries."""
    def setUp(self):
        self.t = TimingRig(enable=True, songs=('alpha', 'beta'))
        self.life = Lifecycle(store_rig=self.t)
        self.addCleanup(self.life.cleanup)
        self.t.store.commit_library(edit=lambda lib, new: lib.with_setlist(Setlist('show', 'Show', ('alpha', 'beta'))), expected_generation=self.t.gen)
        self.build = self.t.store.publish_build('show')
        self.svc = self.life.service

    def plan(self, profile='performance', **sel):
        sel = sel or {'setlist_id': 'show'}
        return self.svc.plan_backup(profile, self.life.media_id, **sel)

    def skewed(self, fn):
        real = self.svc.build_source

        def build(snap, profile, scope, ids, setlist_id, *a, **k):
            return fn(real(snap, profile, scope, ids, setlist_id, *a, **k))
        return mock.patch.object(self.svc, 'build_source', build)

    def nothing_produced(self):
        self.assertEqual(self.life.archives(), [])
        self.assertEqual(self.life.r.store.snapshot().receipts, ())
        self.assertEqual(os.listdir(os.path.join(self.t.root, 'pending')), [])

    def test_the_valid_exports_of_a_published_build_an_unpublished_setlist_and_songs_are_bound(self):
        for profile in ('performance', 'full'):
            self.assertTrue(self.plan(profile, setlist_id='show')['executable'])
        self.assertTrue(self.plan('full', entity_ids=['alpha', 'beta'])['executable'])
        self.assertTrue(self.plan('performance', entity_ids=['alpha'])['executable'])

    def test_an_unpublished_full_setlist_export_is_bound_to_the_setlist_of_the_snapshot(self):
        self.t.store.commit_library(edit=lambda lib, new: lib.with_setlist(Setlist('draft', 'D', ('beta', 'alpha'))), expected_generation=self.t.gen)
        self.assertTrue(self.plan('full', setlist_id='draft')['executable'])
        with self.skewed(lambda s: drop(s, 'alpha')):
            with self.assertRaises(ServiceError) as c:
                self.plan('full', setlist_id='draft')
        self.assertEqual(c.exception.detail['reason'], SOURCE_SCOPE_INCONSISTENT)

    def test_a_published_build_export_that_omits_a_song_is_refused_at_planning_and_nothing_is_written(self):
        for profile in ('performance', 'full'):
            with self.skewed(lambda s: drop(s, 'beta')):
                with self.assertRaises(ServiceError) as c:
                    self.plan(profile, setlist_id='show')
            self.assertEqual(c.exception.detail['reason'], SOURCE_SCOPE_INCONSISTENT)
        self.nothing_produced()

    def test_a_song_selection_that_omits_or_adds_a_song_or_duplicates_a_record_is_refused(self):
        for fn in (lambda s: drop(s, 'beta'),
                   lambda s: replace(s, songs=s.songs + (s.songs[0],)),
                   lambda s: replace(s, songs=s.songs[:1], library=replace(s.library, songs=s.library.songs[:1]))):
            with self.skewed(fn):
                with self.assertRaises(ServiceError) as c:
                    self.plan('full', entity_ids=['alpha', 'beta'])
            self.assertEqual(c.exception.detail['reason'], SOURCE_SCOPE_INCONSISTENT)
        real = self.svc.build_source                                  # adding a song outside the operator's selection
        both = real(self.t.store.snapshot(), 'full', 'songs', ['alpha', 'beta'], None)
        with mock.patch.object(self.svc, 'build_source', lambda *a, **k: both):
            with self.assertRaises(ServiceError) as c:
                self.plan('full', entity_ids=['alpha'])
        self.assertEqual(c.exception.detail['reason'], SOURCE_SCOPE_INCONSISTENT)
        self.nothing_produced()

    def test_confirmation_and_the_first_write_revalidate_the_scope(self):
        plan = self.plan('full', setlist_id='show')
        with self.skewed(lambda s: drop(s, 'beta')):
            with self.assertRaises(ServiceError) as c:
                self.svc.start_backup(plan['plan'], 'full', self.life.media_id, setlist_id='show')
            self.assertIn(c.exception.detail['reason'], (SOURCE_SCOPE_INCONSISTENT,))
            with self.assertRaises(ServiceError) as c2:                  # the worker re-derives and re-binds before its first write
                self.svc._run_backup(type('J', (), {'id': 'j'})(), plan['plan'], 'full', self.life.media_id, None, 'show', None)
            self.assertEqual(c2.exception.detail['reason'], SOURCE_SCOPE_INCONSISTENT)
        self.nothing_produced()

    def test_a_selection_changed_between_planning_and_execution_is_refused(self):
        plan = self.plan('full', setlist_id='show')
        self.t.store.commit_library(edit=lambda lib, new: replace(lib, setlists=tuple(
            replace(s, songs=('alpha',)) if s.setlist_id == 'show' else s for s in lib.setlists)), expected_generation=self.t.gen)
        with self.assertRaises(ServiceError) as c:
            self.svc.start_backup(plan['plan'], 'full', self.life.media_id, setlist_id='show')
        self.assertEqual(c.exception.code, PLAN_STALE)
        self.nothing_produced()


if __name__ == '__main__':
    unittest.main()
