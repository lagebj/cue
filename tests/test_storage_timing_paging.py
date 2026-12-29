"""PR 40 F06 and F07: every song that retains timing knowledge is reachable through bounded, deterministic, generation-fenced pages
(`inspect.timing_retention`), and removal is offered only as far as the appliance can actually perform it. Real temporary stores; the controller
path is the simulated logical controller. No hardware."""
import unittest

from cue.store import timing_retention as TRT
from cue.store import view as V
from tests.pinrig import PinRig
from tests.test_storage_timing_controller import Wired


def names(n):
    return tuple(f's{k:03d}' for k in range(n))


def fill(r, n):
    for k in range(n):
        r.observe(k, song=f's{k:03d}')


def walk(page, limit=100):
    out, cur, pages = [], None, 0
    while True:
        p = page(cur, None)
        assert 'refused' not in p, p
        out += [x['song_id'] for x in p['songs']]
        pages += 1
        cur = p['next_cursor']
        if cur is None or pages > limit:
            return out, pages


class Pages(unittest.TestCase):
    def rig(self, n):
        r = PinRig(songs=names(n))
        self.addCleanup(r.cleanup)
        fill(r, n)
        return r, V.timing_page_of(r.store)

    def test_more_than_64_songs_are_all_reachable_exactly_once_in_a_stable_order(self):
        r, page = self.rig(70)
        got, pages = walk(page)
        self.assertEqual(got, sorted(names(70)))                                        # none missing, none repeated, deterministic order
        self.assertEqual(pages, 3)
        self.assertEqual(walk(page)[0], got)                                            # repeatable
        self.assertEqual(page(None, None)['total_songs'], 70)
        self.assertEqual(len(V.library_view(r.store.snapshot())['timing']['songs']), 64)    # the summary stays bounded...
        self.assertTrue(V.library_view(r.store.snapshot())['timing']['truncated'])
        self.assertEqual(V.library_view(r.store.snapshot())['timing']['more_via'], 'inspect.timing_retention')   # ...and says where the rest is

    def test_the_accepted_maximum_of_512_songs_is_fully_browsable_with_bounded_pages(self):
        r, page = self.rig(TRT.MAX_SONGS)
        got, pages = walk(page, 40)
        self.assertEqual((len(got), len(set(got)), pages), (512, 512, 512 // TRT.PAGE))
        first = page(None, None)
        self.assertLessEqual(len(first['songs']), TRT.PAGE)
        self.assertLess(len(repr(first)), 64 * 1024)                                      # a page is small; detail is one song at a time

    def test_the_final_retained_song_is_reachable_by_page_and_by_selection(self):
        r, page = self.rig(70)
        last = sorted(names(70))[-1]
        self.assertEqual(walk(page)[0][-1], last)
        d = page(None, last)
        self.assertEqual((d['song_state'], d['song']['song_id']), ('knowledge', last))
        self.assertIn('working', d['song'])                                              # full detail only on selection
        self.assertNotIn('working', page(None, None)['songs'][0])

    def test_selection_distinguishes_no_knowledge_not_retained_and_unavailable(self):
        r, page = self.rig(3)
        self.assertEqual(page(None, 's002')['song_state'], 'knowledge')
        r.store.reset('s002', reviewed=sorted({o.digest for o in r.store.snapshot().timing.song('s002').observations}), mode='management',
                      authorised=True, idle=lambda: True, expected_generation=r.store.catalog.generation)
        self.assertEqual(page(None, 's002')['song_state'], 'no_timing_knowledge')
        self.assertEqual(page(None, 'nothere')['song_state'], 'not_retained')
        plain = PinRig(enable=False)
        self.addCleanup(plain.cleanup)
        p = V.timing_page_of(plain.store)(None, None)
        self.assertEqual((p['capability'], p['unavailable_because'], p['songs']), ('unavailable', ['TIMING_NOT_ENABLED'], []))
        empty = PinRig()
        self.addCleanup(empty.cleanup)
        e = V.timing_page_of(empty.store)(None, None)
        self.assertEqual((e['capability'], e['songs'], e['total_songs'], e['next_cursor']), ('available', [], 0, None))   # enabled and empty

    def test_a_cursor_from_another_generation_is_stale_and_never_continues_silently(self):
        r, page = self.rig(70)
        cur = page(None, None)['next_cursor']
        r.observe(99, song='s000')                                                        # the library changed between page requests
        self.assertEqual(page(cur, None)['refused'], 'REVIEW_STALE')
        again = page(None, None)
        self.assertIsNotNone(again['next_cursor'])
        self.assertNotIn('refused', page(again['next_cursor'], None))

    def test_malformed_or_out_of_range_cursors_are_invalid(self):
        r, page = self.rig(40)
        gen = page(None, None)['generation']
        for bad in ('x', 'g1-2', f'g{gen}-', f'g{gen}-999999', f'g{gen}-99'):
            with self.subTest(cursor=bad):
                self.assertIn(page(bad, None).get('refused'), ('SELECTION_INVALID', 'REVIEW_STALE'))
        self.assertEqual(page(f'g{gen}-99', None)['refused'], 'SELECTION_INVALID')

    def test_a_song_whose_knowledge_was_removed_is_no_longer_retained_in_the_view(self):
        r, page = self.rig(3)
        self.assertEqual(page(None, 's001')['song_state'], 'knowledge')
        r.store.reset('s001', reviewed=sorted({o.digest for o in r.store.snapshot().timing.song('s001').observations}),
                      mode='management', authorised=True, idle=lambda: True, expected_generation=r.store.catalog.generation)
        self.assertEqual(page(None, 's001')['song_state'], 'no_timing_knowledge')
        self.assertEqual(walk(page)[0], ['s000', 's002'])


class ControllerPages(unittest.TestCase):
    def test_the_operation_is_bounded_inspect_only_and_validates_its_payload(self):
        w = Wired(songs=names(70))
        self.addCleanup(w.close)
        fill(w.r, 70)
        r = w.c.send('inspect.timing_retention')
        self.assertEqual((r.outcome, len(r.result['songs']), r.result['total_songs']), ('accepted', 32, 70))
        r2 = w.c.send('inspect.timing_retention', {'cursor': r.result['next_cursor']})
        self.assertEqual(r2.result['offset'], 32)
        d = w.c.send('inspect.timing_retention', {'song_id': 's069'})
        self.assertEqual(d.result['song_state'], 'knowledge')
        for bad in ({'cursor': 'x y'}, {'cursor': 'a' * 65}, {'bogus': 1}, {'cursor': 5}):
            self.assertEqual(w.c.send('inspect.timing_retention', bad).outcome, 'rejected', bad)
        r.result['next_cursor']
        w.r.observe(77, song='s000')
        self.assertEqual(w.c.send('inspect.timing_retention', {'cursor': r.result['next_cursor']}).reason, 'REVIEW_STALE')


class EligibilityIsNotAvailability(unittest.TestCase):
    def test_removal_is_not_offered_as_executable_without_an_attached_executor(self):
        none = Wired(backup=False)
        self.addCleanup(none.close)
        none.r.observe(1, song='alpha')
        t = none.c.send('inspect.library').result['timing']
        song = t['songs'][0]['working']['removal']
        self.assertTrue(song['eligible'])                                                  # the material satisfies the rules...
        m = t['management']
        self.assertFalse(m['capabilities']['working_timing_removal'])                      # ...but this appliance cannot perform it
        self.assertFalse(m['executable_now']['working_timing_removal'])
        self.assertIn('not attached', m['wiring'])

    def test_an_attached_executor_makes_only_working_timing_removal_available(self):
        w = Wired()
        self.addCleanup(w.close)
        w.r.observe(1, song='alpha')
        m = w.c.send('inspect.library').result['timing']['management']
        self.assertTrue(m['capabilities']['working_timing_removal'])
        self.assertTrue(m['executable_now']['working_timing_removal'])

    def test_storage_remove_for_unsupported_selections_refuses_cleanly(self):
        none = Wired(backup=False)
        self.addCleanup(none.close)
        none.r.observe(1, song='alpha')
        ids = [none.handles()['removal']['reset_handle']]
        r = none.c.send('storage.remove', {'entity_ids': ids, 'review_id': 'x'}, expect=none.rev())
        self.assertEqual(r.outcome, 'unavailable')                                         # the capability row does not exist: nothing is attempted
        self.assertEqual(len(none.r.store.catalog.timing.song('alpha').observations), 1)
        w = Wired()
        self.addCleanup(w.close)
        w.r.observe(1, song='alpha')
        r = w.c.send('storage.remove', {'entity_ids': ['d-not-a-draft'], 'review_id': 'x'}, expect=w.rev())
        self.assertEqual(r.outcome, 'rejected')                                            # the timing executor is not an executor for other removals
        self.assertEqual(len(w.r.store.catalog.timing.song('alpha').observations), 1)


if __name__ == '__main__':
    unittest.main()
