"""V4.1 second review remediation, F03: post-backup totals are set-based physical bytes, never sums of per-song
figures; they agree with the batch removal planner (spec 11.5.3, 11.5.4; A105, A106)."""
import dataclasses
import unittest

from cue.storage import inventory as I
from cue.storage import review as R
from tests.storagerig import receipt


def inv_of(songs, assets, receipts=(), setlists=(), drafts=()):
    return I.Inventory(1, assets={d: I.StoredAsset(d, n, 'created') for d, n in assets.items()}, songs=tuple(songs),
                       setlists=tuple(setlists), receipts=tuple(receipts), drafts=tuple(drafts))


def song(sid, assets, rev=1, **kw):
    return I.SongEntry(sid, sid.upper(), rev, {d: I.PLAYBACK for d in assets}, **kw)


ASSETS = {'u_a': 100, 'u_b': 200, 'shared': 400}


def pair(**kw):
    return [song('a', ('u_a', 'shared'), **kw.get('a', {})), song('b', ('u_b', 'shared'), **kw.get('b', {}))]


def backup(inv, rid='r1'):
    return R.backup_summary(inv, rid)['removable']


FULL = receipt('r1', {'a': 1, 'b': 1}, closure=('u_a', 'u_b', 'shared'))


class ReviewedTwoSongsSharingOneAssetTests(unittest.TestCase):
    def test_both_protected_report_700_not_1100(self):
        inv = inv_of(pair(a=dict(pinned=True), b=dict(pinned=True)), ASSETS, [FULL])
        r = backup(inv)
        self.assertEqual((r['protected_bytes'], r['jointly_reclaimable_bytes']), (700, 0))

    def test_both_eligible_with_the_whole_closure_report_700_jointly_not_300(self):
        inv = inv_of(pair(), ASSETS, [FULL])
        r = backup(inv)
        self.assertEqual((r['jointly_reclaimable_bytes'], r['covered_by_this_backup_bytes'], r['protected_bytes']),
                         (700, 700, 0))
        plan = R.plan(inv, R.ARCHIVE, ['a', 'b'])
        self.assertEqual(plan.freed_bytes, r['jointly_reclaimable_bytes'])     # agrees with the real batch plan
        self.assertTrue(plan.executable)

    def test_one_song_alone_frees_only_its_individual_bytes(self):
        inv = inv_of(pair(), ASSETS, [FULL])
        s = R.backup_summary(inv, 'r1')
        rows = {x['id']: x for x in s['songs']}
        self.assertEqual((rows['a']['individually_reclaimable_bytes'], rows['b']['individually_reclaimable_bytes']), (100, 200))
        self.assertEqual((rows['a']['shared_with_other_eligible_bytes'], rows['b']['shared_with_other_eligible_bytes']), (400, 400))
        self.assertIn('freed only when both are selected', rows['a']['consequence'])
        self.assertEqual(R.plan(inv, R.ARCHIVE, ['a']).freed_bytes, 100)
        self.assertIn('every eligible song', s['removable']['jointly_note'])


class SharingCombinationTests(unittest.TestCase):
    def test_shared_between_protected_and_eligible_keeps_the_shared_bytes_protected(self):
        inv = inv_of(pair(a=dict(pinned=True)), ASSETS, [FULL])
        r = backup(inv)
        self.assertEqual((r['protected_bytes'], r['jointly_reclaimable_bytes']), (500, 200))
        plan = R.plan(inv, R.ARCHIVE, ['b'])
        self.assertEqual(plan.freed_bytes, 200)

    def test_a_retained_draft_outside_the_selection_protects_what_it_shares(self):
        draft = I.DraftEntry('k', 'Take', {'shared': I.EDITABLE}, disposable=False)
        inv = inv_of(pair(), ASSETS, [FULL], drafts=[draft])
        r = backup(inv)
        self.assertEqual((r['protected_bytes'], r['jointly_reclaimable_bytes']), (400, 300))

    def test_a_disposable_holder_outside_the_backup_is_reported_as_needing_selection(self):
        draft = I.DraftEntry('k', 'Candidate', {'shared': I.EDITABLE}, disposable=True)
        inv = inv_of(pair(), ASSETS, [FULL], drafts=[draft])
        r = backup(inv)
        self.assertEqual((r['jointly_reclaimable_bytes'], r['needs_other_eligible_entities_bytes'], r['protected_bytes']),
                         (300, 400, 0))

    def test_three_songs_sharing_one_asset(self):
        songs = [song('a', ('u_a', 'shared')), song('b', ('u_b', 'shared')), song('c', ('u_c', 'shared'))]
        assets = {**ASSETS, 'u_c': 50}
        rc = receipt('r1', {'a': 1, 'b': 1, 'c': 1}, closure=tuple(assets))
        inv = inv_of(songs, assets, [rc])
        self.assertEqual(backup(inv)['jointly_reclaimable_bytes'], 750)
        self.assertEqual(R.plan(inv, R.ARCHIVE, ['a', 'b', 'c']).freed_bytes, 750)
        inv2 = inv_of([dataclasses.replace(songs[0], pinned=True)] + songs[1:], assets, [rc])
        r2 = backup(inv2)
        self.assertEqual((r2['protected_bytes'], r2['jointly_reclaimable_bytes']), (500, 250))
        self.assertEqual(R.plan(inv2, R.ARCHIVE, ['b', 'c']).freed_bytes, 250)

    def test_one_receipt_covering_an_asset_referenced_by_several_songs_counts_it_once(self):
        rc = receipt('r1', {'a': 1, 'b': 1}, closure=('shared',), profile='performance')
        r = backup(inv_of(pair(), ASSETS, [rc]))
        self.assertEqual((r['covered_by_this_backup_bytes'], r['not_covered_by_this_backup_bytes']), (400, 300))
        self.assertEqual(r['jointly_reclaimable_bytes'], 700)

    def test_partial_performance_and_full_project_coverage(self):
        songs = [song('a', ('u_a',)), I.SongEntry('b', 'B', 1, {'u_b': I.PLAYBACK, 'src': I.EDITABLE}, created=True)]
        assets = {'u_a': 100, 'u_b': 200, 'src': 1000}
        perf = receipt('r1', {'a': 1, 'b': 1}, profile='performance', closure=('u_a', 'u_b'))
        r = backup(inv_of(songs, assets, [perf]))
        self.assertEqual((r['covered_by_this_backup_bytes'], r['not_covered_by_this_backup_bytes']), (300, 1000))
        self.assertIn('playback-only', r['note'])
        full = receipt('r1', {'a': 1, 'b': 1}, closure=tuple(assets))
        r = backup(inv_of(songs, assets, [full]))
        self.assertEqual((r['covered_by_this_backup_bytes'], r['not_covered_by_this_backup_bytes']), (1300, 0))

    def test_current_and_historical_receipts_are_kept_apart(self):
        old = receipt('old', {'a': 1, 'b': 1}, closure=('u_b',))
        new = receipt('r1', {'a': 1, 'b': 1}, profile='performance', closure=('u_a', 'shared'))
        r = backup(inv_of(pair(), ASSETS, [old, new]))
        self.assertEqual((r['covered_by_this_backup_bytes'], r['covered_by_another_verified_backup_bytes'],
                          r['not_covered_by_any_verified_backup_bytes']), (500, 200, 0))

    def test_a_modified_revision_is_not_in_the_summary(self):
        inv = inv_of([song('a', ('u_a', 'shared')), song('b', ('u_b', 'shared'), rev=2)], ASSETS, [FULL])
        s = R.backup_summary(inv, 'r1')
        self.assertEqual((s['removable']['jointly_reclaimable_bytes'], s['removable']['needs_other_eligible_entities_bytes']),
                         (100, 400))                  # b changed since: not covered, so the shared asset needs b selected
        self.assertFalse({x['id']: x for x in s['songs']}['b']['current'])

    def test_mixed_selections_never_claim_the_protected_part(self):
        inv = inv_of([song('a', ('u_a',), pinned=True), song('b', ('u_b',)), song('c', ('u_c',))],
                     {'u_a': 100, 'u_b': 200, 'u_c': 50},
                     [receipt('r1', {'a': 1, 'b': 1, 'c': 1}, closure=('u_a', 'u_b', 'u_c'))])
        r = backup(inv)
        self.assertEqual((r['protected_bytes'], r['jointly_reclaimable_bytes']), (100, 250))
        plan = R.plan(inv, R.ARCHIVE, ['a', 'b', 'c'])
        self.assertEqual((plan.executable, plan.freed_bytes, plan.eligible_subset_bytes), (False, 0, 250))

    def test_no_physical_byte_is_counted_twice_and_a_failed_backup_offers_nothing(self):
        inv = inv_of(pair(), ASSETS, [FULL])
        r = backup(inv)
        self.assertEqual(r['jointly_reclaimable_bytes'] + r['protected_bytes'] + r['needs_other_eligible_entities_bytes'],
                         sum(ASSETS.values()))
        bad = inv_of(pair(), ASSETS, [receipt('r1', {'a': 1, 'b': 1}, status='failed', closure=tuple(ASSETS))])
        self.assertIsNone(R.backup_summary(bad, 'r1')['removable'])

    def test_a_bounded_list_reports_totals_over_every_song_and_says_it_is_truncated(self):
        n = 100
        songs = [song(f's{i:03d}', (f'u{i}',)) for i in range(n)]
        assets = {f'u{i}': 10 for i in range(n)}
        rc = receipt('r1', {s.song_id: 1 for s in songs}, closure=tuple(assets))
        s = R.backup_summary(inv_of(songs, assets, [rc]), 'r1')
        self.assertEqual((s['songs_total'], s['songs_shown'], s['truncated']), (100, 64, True))
        self.assertEqual(s['removable']['jointly_reclaimable_bytes'], 1000)      # not 640


if __name__ == '__main__':
    unittest.main()
