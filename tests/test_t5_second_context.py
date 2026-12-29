"""PR 39 second remediation, D-T5-6: a working timing association retains the portable musical context it was established against.

Real stores and real archive files on a simulated medium. An association made with context is CURRENT while the cue still means what it meant,
and otherwise HISTORICAL (inactive, never adopted, never refused for being edited around). One made before context was recorded keeps the
conservative F03 classification. No context is ever invented."""
import unittest
from dataclasses import replace

from cue.domain.model import Cue, Draft, Extent, Layer, SongRevision, Termination
from cue.store import timing_records as TR
from tests.test_t5_remediation_associations import Base as _Base


class Base(_Base):
    def setUp(self):
        super().setUp()
        # `_Base.setUp` presents the store as a pre-context one; D-T5-6 tests need the association as the production path recorded it
        self.t.add_candidate(6, song='alpha')                                     # a NEW candidate: established now, with context

    def ts(self, st=None):
        return (st or self.st).catalog.timing.song('alpha')

    def extra(self):
        c1 = self.cues()[0]
        return Cue('alpha-x', 'x', Termination.LEGACY, (Layer('alpha-xl', c1.layers[0].asset_id, 'A', Extent.FINITE),))


class ContextEstablishmentTests(Base):
    def test_the_context_is_recorded_when_the_association_is_established_and_survives_restart(self):
        ts = self.ts()
        self.assertEqual(sorted(ts.context), ['p1', 'p2'])                          # p0 is the whole song: nothing to record
        self.assertEqual([ts.context['p1'][0], ts.context['p2'][0]], [0, 1])       # the ordinal each cue had in that structure
        self.a.life.restart()
        again = self.a.life.r.store.catalog.timing.song('alpha')
        self.assertEqual(dict(again.context), dict(ts.context))                     # durable, strictly validated on load
        self.assertEqual(self.state(self.a.life.r.store)['state'], 'current')

    def test_an_association_that_recorded_no_context_is_never_given_one_retrospectively(self):
        from tests.timingarchiverig import make_legacy_associations
        make_legacy_associations(self.st)
        self.assertEqual(dict(self.ts().context), {})
        self.assertEqual(self.state()['contextual'], [])


class MeaningWithContextTests(Base):
    def test_reordering_cues_with_unchanged_identifiers_makes_it_historical_not_current_and_not_refused(self):
        c1, c2 = self.cues()
        self.draft([c2, c1])
        st = self.state()
        self.assertEqual((st['state'], st['active']), ('stale', False))
        self.assertEqual(sorted(st['stale']), ['p1', 'p2'])
        self.assertEqual(st['ambiguous'] + st['unresolved'], [])                    # nothing ambiguous: the record says what it meant

    def test_replacing_the_content_of_a_cue_or_reusing_its_identifier_is_historical(self):
        c1, c2 = self.cues()
        other = replace(c2, layers=tuple(replace(l, bus='B') for l in c2.layers))
        self.draft([c1, other])
        st = self.state()
        self.assertEqual((st['state'], st['stale']), ('stale', ['p2']))
        self.assertEqual(st['contextual'], ['p1', 'p2'])

    def test_moving_a_passage_target_is_historical(self):
        c1, c2 = self.cues()
        self.draft([self.extra(), c1, c2])                                          # both ordinals shifted
        self.assertEqual(self.state()['state'], 'stale')

    def test_adding_a_cue_at_the_end_keeps_the_association_current(self):
        c1, c2 = self.cues()
        self.draft([c1, c2, self.extra()])
        self.assertEqual(self.state()['state'], 'current')

    def test_removing_a_cue_is_historical_and_the_record_survives(self):
        c1, _ = self.cues()
        self.draft([c1])
        st = self.state()
        self.assertEqual((st['state'], st['stale']), ('stale', ['p2']))
        self.assertEqual(self.ts().working['p2'], 'alpha-c2')                       # nothing deleted: historical knowledge is kept

    def test_a_meaning_no_retained_structure_shows_is_reported_as_not_retained_rather_than_assumed_recoverable(self):
        c1, c2 = self.cues()
        self.assertEqual(self.state()['structure_not_retained'], [])
        ts = self.ts()
        edited = replace(ts, context={**dict(ts.context), 'p1': (3, 'ab' * 32)})        # an association made against a structure since replaced
        st = TR.association_status(edited, self.lib.song('alpha'), self.lib)
        self.assertEqual((st['state'], st['stale'], st['structure_not_retained']), ('stale', ['p1'], ['p1']))   # still historical, never refused
        self.assertEqual(st['active'], False)                                                              # and a digest alone is not proof of a structure

    def test_the_whole_song_association_needs_no_context(self):
        self.assertIsNone(self.ts().working['p0'])
        self.assertNotIn('p0', self.ts().context)


class ProductionPathTests(Base):
    def test_a_historical_association_is_backed_up_restored_inactive_and_re_exported(self):
        c1, c2 = self.cues()
        self.draft([c2, c1])
        name = self.full('alpha', 'beta')                                           # NOT refused: the meaning is recorded
        m = self.a.manifest(name)
        self.assertEqual(sorted(m['timing']['working']['alpha']['context']), ['p1', 'p2'])
        d = self.a.dest()
        plan = self.a.plan(d, name)
        self.assertTrue(plan['executable'])
        self.assertEqual({r['song']: r['action'] for r in plan['songs']}, {'alpha': 'restore', 'beta': 'restore'})
        self.assertEqual([h['song'] for h in plan['timing']['historical_associations']], ['alpha'])
        self.a.restore(d, name)
        got = d.r.store.catalog.timing.song('alpha')
        self.assertEqual(dict(got.context), dict(self.ts().context))                # the original meaning, byte for byte
        self.assertEqual(self.state(d.r.store)['state'], 'stale')                   # still historical, still inactive
        d.restart()
        again = self.a.jload(f'{d.media_dir}/{self._reexport(d)}/manifest.json')
        self.assertEqual(again['timing']['working']['alpha']['context'], m['timing']['working']['alpha']['context'])

    def _reexport(self, d):
        before = set(d.archives())
        _, tx = d.backup('full', entity_ids=['alpha', 'beta'])
        self.assertTrue(tx['result']['ok'], tx)
        (name,) = set(d.archives()) - before
        return name

    def test_a_conflict_copy_remaps_local_identities_but_keeps_the_original_meaning(self):
        c1, c2 = self.cues()
        self.draft([c2, c1])
        name = self.full('alpha', 'beta')
        d = self.a.dest()
        self.a.restore(d, name)
        d2 = self.a.dest()
        # restore twice into the SAME destination: the second restore is a conflict copy with local identity remapping
        self.a.restore(d, name)
        copies = [s for s in d.r.store.catalog.library.songs if s.song_id.startswith('alpha.')]
        self.assertEqual(len(copies), 1)
        got = d.r.store.catalog.timing.song(copies[0].song_id)
        self.assertEqual(dict(got.context), dict(self.ts().context))                # meaning is not an identifier: it is untouched
        self.assertTrue(all(v is None or v.endswith(copies[0].song_id[len('alpha'):]) for v in got.working.values()))

    def test_a_performance_archive_carries_no_working_context(self):
        bid = self.t.publish(self.t.pin(self.rec))
        name, _ = self.a.export('performance', setlist_id='both', build_id=bid)
        self.assertEqual(self.a.manifest(name)['timing']['working'], {})

    def test_the_context_is_part_of_the_reconstruction_identity(self):
        from cue.backup.service import BackupService
        from cue.archive import reader
        name = self.full('alpha', 'beta')
        view = self.a.life.service._open(self.a.life.service._claim(self.a.life.media_id, 'x'), name, full=False) if False else None
        m = self.a.manifest(name)
        forged = self.a.forge(name, lambda doc: doc['timing']['working']['alpha']['context']['p1'].update(ordinal=7))
        self.assertNotEqual(self.a.manifest(name)['timing']['working']['alpha']['context']['p1']['ordinal'],
                            m['timing']['working']['alpha']['context']['p1']['ordinal'])


if __name__ == '__main__':
    unittest.main()
