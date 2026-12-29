"""V4T T5: timing-aware RESTORATION on the production path: the explicit store transition is never made implicitly, an equal logical identity is
a conflict (a new identity, never an overwrite), cue identities follow the song's own remapping, a historical association is preserved as stale
and inactive (O-T5-1) or refused with a stable reason, an unsupported document refuses its song as a unit while independent songs follow the
plan, and a restore never activates, plays, approves or promotes anything. Real temporary stores, a simulated medium: no hardware evidence."""
import unittest
from dataclasses import replace

from cue.domain.model import Cue, Draft, Extent, Layer, Termination
from cue.store import timing_records as TR
from tests.timingarchiverig import ArchRig


class Base(unittest.TestCase):
    def setUp(self):
        self.a = ArchRig()
        self.addCleanup(self.a.cleanup)
        self.t, self.st = self.a.t, self.a.st
        self.t.observe(1)
        self.rec = self.t.approved('alpha', 0)
        self.t.add_candidate(5, song='alpha', based_on=self.rec.revision_id, based_digest=self.rec.revision_digest)

    def full(self, *ids):
        return self.a.export('full', entity_ids=list(ids or ['alpha', 'beta']))[0]

    def rows(self, plan):
        return {r['song']: r for r in plan['songs']}


class StoreTransitionTests(Base):
    def test_a_format_1_destination_refuses_the_timing_songs_and_never_enables_timing(self):
        name = self.full()
        d = self.a.dest(enable=False)
        plan = self.a.plan(d, name)
        rows = self.rows(plan)
        self.assertEqual((rows['alpha']['action'], rows['alpha']['reason'], rows['beta']['action']), ('skip', 'TIMING_NOT_ENABLED', 'restore'))
        self.assertIn('enabled', rows['alpha']['explanation'])
        self.assertEqual([x['reason'] for x in plan['timing']['refused']], ['TIMING_NOT_ENABLED'])
        res = self.a.restore(d, name)
        self.assertEqual(res['restored'], [{'archived': 'beta', 'local': 'beta'}])             # the independent song follows the existing plan
        self.assertIsNone(d.r.store.catalog.timing)                                           # the explicit one-way transition was NOT made
        self.assertEqual([s.song_id for s in d.r.store.catalog.library.songs], ['beta'])      # and nothing of alpha was written, not even partly

    def test_nothing_executable_when_every_selected_song_needs_timing(self):
        name = self.full('alpha')
        d = self.a.dest(enable=False)
        self.assertFalse(self.a.plan(d, name)['executable'])

    def test_a_pinned_performance_is_not_restored_without_the_timing_it_needs(self):
        pinned = self.t.publish(self.t.pin(self.rec))
        name, _ = self.a.export('performance', setlist_id='both', build_id=pinned)
        d = self.a.dest(enable=False)
        res = self.a.restore(d, name)
        self.assertEqual((res['outcome'], res['build'], res['build_omitted']), ('restored_without_build', None, 'partial_selection'))
        self.assertIn('NOT re-created', res['build_note'])                                    # never claims the original performance came back
        self.assertEqual(d.r.store.snapshot().builds, ())


class NoSideEffectTests(Base):
    def test_a_restore_never_starts_audio_activates_approves_or_promotes(self):
        name = self.full('alpha')
        d = self.a.dest()
        before = d.r.store.snapshot()
        res = self.a.restore(d, name)
        after = d.r.store.snapshot()
        self.assertEqual((after.active, after.previous, after.builds), (before.active, before.previous, ()))
        self.assertEqual((res['activated'], res['armed'], res['starts_audio'], res['timing']['approved'], res['timing']['promoted'],
                          res['timing']['activated']), (False,) * 6)
        got = d.r.store.catalog.timing.song('alpha')
        self.assertEqual(len(got.revisions), 1)                                               # the working candidate stays a candidate
        self.assertEqual(got.current_candidate.digest, self.st.catalog.timing.song('alpha').current_candidate.digest)

    def test_the_missing_runtime_capability_is_reported_explicitly(self):
        name = self.full('alpha')
        plan = self.a.plan(self.a.dest(), name)
        self.assertEqual(plan['playback'], {'supported_by_this_release': False, 'unsupported_required': ['adaptive_timing']})


class ConflictTests(Base):
    def test_a_second_restore_of_the_same_archive_is_a_copy_with_new_logical_identities_and_no_overwrite(self):
        name = self.full('alpha')
        d = self.a.dest()
        self.a.restore(d, name)
        first = d.r.store.catalog.timing.song('alpha')
        objects = len(d.r.store.catalog.objects)
        res = self.a.restore(d, name)
        (copy,) = res['copies']
        local = res['restored'][0]['local']
        cat = d.r.store.catalog
        self.assertEqual(cat.timing.song('alpha'), first)                                      # the existing knowledge is untouched, byte for record
        dup = cat.timing.song(local)
        self.assertEqual([r.revision_digest for r in dup.revisions], [r.revision_digest for r in first.revisions])    # same CONTENT ...
        self.assertTrue({r.revision_id for r in dup.revisions}.isdisjoint({r.revision_id for r in first.revisions}))   # ... a distinct LOGICAL identity
        self.assertEqual(len(cat.objects), objects)                                             # no document was stored twice
        self.assertEqual(res['timing']['revision_identities_reassigned'], 1)
        self.assertEqual(copy, 'alpha')

    def test_an_equal_revision_id_with_a_different_digest_is_a_conflict_never_an_overwrite(self):
        name = self.full('alpha')
        d, theirs = self.a.dest_with_timing()
        mine = self.rec.revision_id
        import json
        self.a.forge(name, lambda m: m.update(json.loads(json.dumps(m).replace(mine, theirs.revision_id))))      # the SAME identity, other content
        before = d.r.store.catalog.timing.song('alpha')
        res = self.a.restore(d, name)
        after = d.r.store.catalog.timing
        self.assertEqual(after.song('alpha'), before)                                          # their revision is untouched
        (loc,) = [x['local'] for x in res['restored']]
        self.assertNotEqual(loc, 'alpha')
        new_ids = {r.revision_id for r in after.song(loc).revisions}
        self.assertNotIn(theirs.revision_id, new_ids)                                           # restored under a NEW logical identity
        self.assertEqual(after.song(loc).revisions[0].revision_digest, self.rec.revision_digest)     # with the original immutable meaning
        self.assertNotEqual(theirs.revision_digest, self.rec.revision_digest)

    def test_the_cue_identities_of_a_copy_follow_the_song_and_keep_naming_the_same_cues(self):
        name = self.full('alpha')
        d = self.a.dest()
        self.a.restore(d, name)
        res = self.a.restore(d, name)
        loc = res['restored'][0]['local']
        lib = d.r.store.catalog.library
        cues = [c.cue_id for c in lib.song(loc).revisions[0].cues]
        working = d.r.store.catalog.timing.song(loc).working
        self.assertEqual([working['p1'], working['p2']], cues)                                  # the same musical cues, by identity AND by position
        self.assertEqual(working['p0'], None)


class HistoricalAssociationTests(Base):
    def edit_draft(self):
        def edit(lib, new):
            s = lib.song('alpha')
            asset = s.revisions[0].cues[0].layers[0].asset_id
            cue = Cue('alpha-new', 'new cue', Termination.LEGACY, (Layer('alpha-nl', asset, 'A', Extent.FINITE),))
            return replace(lib, songs=tuple(replace(x, draft=Draft('r1', (cue,))) if x.song_id == 'alpha' else x for x in lib.songs))
        self.st.commit_library(edit=edit, expected_generation=self.t.gen)

    def test_a_stale_association_is_preserved_as_historical_inactive_knowledge(self):
        self.edit_draft()                                                                       # the structure moved on: c1 and c2 are history
        ts = self.st.catalog.timing.song('alpha')
        self.assertEqual(TR.association_status(ts, self.st.catalog.library.song('alpha'), self.st.catalog.library)['state'], 'stale')
        name = self.full('alpha')
        d = self.a.dest()
        plan = self.a.plan(d, name)
        (h,) = plan['timing']['historical_associations']
        self.assertEqual((h['song'], h['state'], h['active']), ('alpha', 'stale', False))
        self.assertIn('no longer current', h['explanation'])
        res = self.a.restore(d, name)
        self.assertEqual([x['state'] for x in res['timing']['historical_associations']], ['stale'])
        got = d.r.store.catalog.timing.song('alpha')
        self.assertEqual(dict(got.working), dict(ts.working))                                   # preserved EXACTLY: not re-pointed, not remapped
        st = TR.association_status(got, d.r.store.catalog.library.song('alpha'), d.r.store.catalog.library)
        self.assertEqual((st['state'], st['active']), ('stale', False))                          # still historical and inactive
        self.assertEqual(len(got.revisions), 1)                                                  # restoring history approved nothing

    def test_a_stale_association_in_a_copy_keeps_naming_the_historical_cues_of_the_copy(self):
        self.edit_draft()
        name = self.full('alpha')
        d = self.a.dest()
        self.a.restore(d, name)
        res = self.a.restore(d, name)
        loc = res['restored'][0]['local']
        lib = d.r.store.catalog.library
        history = {c.cue_id for r in lib.song(loc).revisions for c in r.cues}
        got = d.r.store.catalog.timing.song(loc)
        self.assertTrue({v for v in got.working.values() if v} <= history)
        self.assertEqual(TR.association_status(got, lib.song(loc), lib)['state'], 'stale')

    def test_an_association_whose_meaning_cannot_be_reconstructed_refuses_the_song_and_not_the_independent_one(self):
        name = self.full('alpha', 'beta')
        self.a.forge(name, lambda m: (m['timing']['working']['alpha']['cues'].update(p1='nowhere-cue'),
                                      m['timing']['working']['alpha'].pop('context', None)))           # an association made before context was recorded
        d = self.a.dest()
        plan = self.a.plan(d, name)
        rows = self.rows(plan)
        self.assertEqual((rows['alpha']['action'], rows['alpha']['reason'], rows['beta']['action']),
                         ('skip', 'TIMING_ASSOCIATION_UNRECONSTRUCTABLE', 'restore'))
        self.assertIn('cannot be reconstructed', rows['alpha']['explanation'])
        res = self.a.restore(d, name)
        self.assertEqual([x['local'] for x in res['restored']], ['beta'])
        self.assertEqual(d.r.store.catalog.timing.songs.get('alpha'), None)                      # never silently discarded to make it succeed


class DocumentRefusalTests(Base):
    def test_an_unsupported_document_schema_refuses_its_song_as_a_unit_and_independent_songs_follow_the_plan(self):
        name = self.full('alpha', 'beta')
        cand = self.st.catalog.timing.song('alpha').current_candidate.digest
        self.a.replace_document(name, cand, self.a.schema2(self.a.document_bytes(name, cand)))
        d = self.a.dest()
        rows = self.rows(self.a.plan(d, name))
        self.assertEqual((rows['alpha']['action'], rows['alpha']['reason'], rows['beta']['action']), ('skip', 'TIMING_UNSUPPORTED', 'restore'))
        res = self.a.restore(d, name)
        self.assertEqual([x['local'] for x in res['restored']], ['beta'])
        self.assertEqual(d.r.store.catalog.timing.songs.get('alpha'), None)                      # never a partial profile
        self.assertEqual([r['reason'] for r in res['timing']['refused']], ['TIMING_UNSUPPORTED'])

    def test_a_validly_hashed_document_with_invalid_musical_meaning_is_refused(self):
        name = self.full('alpha')
        rev = self.st.catalog.timing.song('alpha').revisions[0].revision_digest
        import json
        doc = json.loads(self.a.document_bytes(name, rev))
        key = next(k for k in doc if k not in ('schema', 'kind'))
        self.assertTrue(key)
        from cue.domain import timing as T
        doc['context']['structure'] = 'f' * 64                                                   # another song structure: the approval is not about THIS song
        self.a.replace_document(name, rev, T.canonical_json(doc))
        rows = self.rows(self.a.plan(self.a.dest(), name))
        self.assertEqual((rows['alpha']['action'], rows['alpha']['reason']), ('skip', 'TIMING_DOCUMENT_INVALID'))


class PublishedPerformanceRestoreTests(Base):
    def test_the_restored_build_pins_the_restored_logical_revision_when_the_identity_had_to_change(self):
        pinned = self.t.publish(self.t.pin(self.rec))
        name, _ = self.a.export('performance', setlist_id='both', build_id=pinned)
        d = self.a.dest()
        self.a.restore(d, name)                                                                  # first: identities kept
        res = self.a.restore(d, name)                                                            # second: a copy, new identities everywhere
        self.assertEqual(res['outcome'], 'restored')
        bid = res['build']
        pb = d.r.store.published_build(bid)
        (pin,) = pb.pins
        rec = d.r.store.catalog.timing.song(pin.song_id).revision(pin.revision_id)
        self.assertEqual((rec.revision_digest, pin.revision_digest), (self.rec.revision_digest,) * 2)
        self.assertNotEqual(pin.revision_id, self.rec.revision_id)                               # a NEW logical identity, rewritten in the pin only
        orig = d.r.store.catalog.timing.song('alpha').revisions[0].revision_id
        self.assertEqual(orig, self.rec.revision_id)                                              # the first restore is untouched
        self.assertEqual(pin.song_id, res['restored'][0]['local'])

    def test_a_subset_of_a_performance_is_not_claimed_to_recover_the_performance(self):
        pinned = self.t.publish(self.t.pin(self.rec))
        name, _ = self.a.export('performance', setlist_id='both', build_id=pinned)
        d = self.a.dest()
        res = self.a.restore(d, name, entity_ids=['alpha'])
        self.assertEqual((res['outcome'], res['build']), ('restored_without_build', None))
        self.assertEqual(d.r.store.snapshot().builds, ())
        self.assertEqual(len(d.r.store.catalog.timing.song('alpha').revisions), 1)               # the song's approved knowledge is still valid knowledge


if __name__ == '__main__':
    unittest.main()
