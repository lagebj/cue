"""V4.1 remediation F03: one eligibility rule for every operator-facing byte figure (spec 11.5.3, 11.5.4; A105, A106)."""
import dataclasses
import unittest

from cue.storage import inventory as I
from cue.storage import review as R
from cue.storage.view import StorageView
from tests.storagerig import inventory, make_ledger, receipt


def view_of(inv):
    led, *_ = make_ledger()
    return StorageView(led, lambda: inv)


def song(v, sid):
    return next(x for x in v.entities()['songs'] if x['id'] == sid)


class ProtectedMaterialReclaimsNothingTests(unittest.TestCase):
    def test_current_and_previous_performance_pinned_and_in_use_songs_report_zero(self):
        base = inventory()
        cases = {
            'current': base,                                                    # a is in the current setlist
            'previous': dataclasses.replace(base, setlists=(I.SetlistEntry('old', 'Old', ('b',), I.PREVIOUS),)),
            'pinned': dataclasses.replace(base, setlists=(), songs=tuple(
                dataclasses.replace(s, pinned=True) if s.song_id == 'b' else s for s in base.songs)),
            'in_use': dataclasses.replace(base, setlists=(), songs=tuple(
                dataclasses.replace(s, in_use=True) if s.song_id == 'b' else s for s in base.songs)),
        }
        target = {'current': 'a', 'previous': 'b', 'pinned': 'b', 'in_use': 'b'}
        for name, inv in cases.items():
            v = view_of(inv)
            e = song(v, target[name])
            self.assertEqual(e['reclaimable_bytes'], 0, name)
            self.assertEqual(e['protected_bytes'], e['bytes'], name)
            item = v.review('archive', [target[name]])['items'][0]
            self.assertEqual((item['eligible'], item['reclaimable_bytes'], item['protected_bytes']),
                             (False, 0, item['total_bytes']), name)
            self.assertFalse(v.review('archive', [target[name]])['executable'], name)
            self.assertEqual(v.review('archive', [target[name]])['freed_bytes'], 0, name)

    def test_material_referenced_by_another_retained_setlist_stays_protected(self):
        inv = dataclasses.replace(inventory(), setlists=(I.SetlistEntry('other', 'Other', ('b',), 'retained'),))
        v = view_of(inv)
        self.assertEqual(song(v, 'b')['reclaimable_bytes'], 0)
        self.assertIn(I.IN_OTHER, song(v, 'b')['states'])

    def test_a_protected_song_sharing_assets_blocks_the_shared_bytes_of_an_eligible_one(self):
        v = view_of(inventory())            # a (current setlist) shares 400 bytes with b
        b = song(v, 'b')
        self.assertEqual((b['bytes'], b['reclaimable_bytes'], b['protected_bytes']), (600, 200, 400))
        item = v.review('archive', ['b'])['items'][0]
        self.assertEqual((item['reclaimable_bytes'], item['protected_bytes']), (200, 400))
        self.assertEqual(v.review('archive', ['b'])['freed_bytes'], 200)    # the shared 400 stay

    def test_two_eligible_songs_sharing_assets_free_the_shared_bytes_only_together(self):
        base = inventory()
        inv = dataclasses.replace(base, setlists=())
        v = view_of(inv)
        a, b = song(v, 'a'), song(v, 'b')
        self.assertEqual((a['reclaimable_bytes'], a['shared_with_other_eligible_bytes']), (100, 400))
        self.assertEqual((b['reclaimable_bytes'], b['shared_with_other_eligible_bytes']), (200, 400))
        self.assertEqual(v.review('archive', ['a'])['freed_bytes'], 100)
        self.assertEqual(v.review('archive', ['b'])['freed_bytes'], 200)
        both = v.review('archive', ['a', 'b'])
        self.assertEqual(both['freed_bytes'], 100 + 200 + 400)               # shared counted once, together
        self.assertEqual(sum(i['reclaimable_bytes'] for i in both['items']), 300)

    def test_a_mixed_selection_is_not_executable_and_claims_nothing_as_freed(self):
        v = view_of(inventory())
        rv = v.review('archive', ['a', 'c'])
        self.assertFalse(rv['executable'])
        self.assertEqual((rv['freed_bytes'], rv['blocked']), (0, ['a']))
        self.assertEqual(rv['eligible_subset_bytes'], 1300)
        led, *_ = make_ledger()
        inv = inventory()
        self.assertEqual(R.revalidate(inv, R.ARCHIVE, ['a', 'c'], rv['review']), R.ASSET_REFERENCED)   # never trimmed

    def test_the_overview_uses_the_same_rule(self):
        o = view_of(inventory()).summary()['overview']
        self.assertEqual(o['protected_material_bytes'], 100 + 400)           # a and the asset it shares with b
        self.assertEqual(o['reclaimable_material_bytes'], 200 + 1300)        # b alone; c with its editable source


class PartialBackupTests(unittest.TestCase):
    """The reviewed reproduction: 300 bytes of playback material backed up, 1,000 bytes of editable source not."""

    def inv(self, **kw):
        return inventory(receipts=(receipt('perf', {'c': 1}, profile='performance', closure=('sha256:c',)),), **kw)

    def test_a_performance_backup_reports_separate_coverage_and_risk(self):
        v = view_of(self.inv())
        s = v.backup('perf')
        r = s['removable']
        self.assertEqual((r['covered_by_this_backup_bytes'], r['not_covered_by_this_backup_bytes'],
                          r['protected_bytes'], r['jointly_reclaimable_bytes']), (300, 1000, 0, 1300))
        self.assertEqual(r['note'], 'This is a playback-only backup: editable material is not in it.')
        row = s['songs'][0]
        self.assertEqual(row['not_covered_roles'], ['editable'])
        self.assertIn('also removes 1000 bytes this backup does not contain (editable material)', row['consequence'])
        self.assertEqual(s['preserves'], 'playback only')
        self.assertEqual((s['preselected'], s['default_action'], s['dismissable']), ([], None, True))

    def test_the_review_it_leads_to_needs_the_doubled_confirmation_and_says_what_is_lost(self):
        rv = view_of(self.inv()).review('archive', ['c'])
        self.assertTrue(rv['requires_backup_acknowledgement'])
        self.assertEqual((rv['freed_backed_up_bytes'], rv['freed_not_backed_up_bytes']), (300, 1000))
        self.assertEqual(rv['items'][0]['would_lose'], ['editing', 'playback'])

    def test_a_full_backup_with_complete_coverage_reports_everything_covered(self):
        inv = inventory(receipts=(receipt('full', {'c': 1}, closure=('sha256:c', 'sha256:csrc')),))
        s = view_of(inv).backup('full')
        self.assertEqual((s['removable']['covered_by_this_backup_bytes'], s['removable']['not_covered_by_this_backup_bytes']),
                         (1300, 0))
        rv = view_of(inv).review('archive', ['c'])
        self.assertFalse(rv['requires_backup_acknowledgement'])
        self.assertEqual((rv['freed_backed_up_bytes'], rv['freed_not_backed_up_bytes']), (1300, 0))

    def test_a_historical_receipt_is_reported_separately_from_the_new_backup(self):
        inv = inventory(receipts=(receipt('old', {'c': 1}, closure=('sha256:csrc',)),
                                  receipt('perf', {'c': 1}, profile='performance', closure=('sha256:c',))))
        row = view_of(inv).backup('perf')['songs'][0]
        self.assertTrue(row['also_covered_by_another_verified_backup'])
        self.assertEqual((row['individually_reclaimable_covered_bytes'], row['individually_reclaimable_not_covered_bytes']), (300, 1000))
        r = view_of(inv).backup('perf')['removable']
        self.assertEqual((r['covered_by_this_backup_bytes'], r['covered_by_another_verified_backup_bytes'],
                          r['not_covered_by_any_verified_backup_bytes']), (300, 1000, 0))
        self.assertEqual(view_of(inv).backup('perf')['media'], 'not_rechecked')   # a receipt is not proof of the medium

    def test_a_changed_revision_inherits_no_coverage_and_a_failed_backup_creates_none(self):
        inv = self.inv()
        changed = dataclasses.replace(inv, songs=tuple(dataclasses.replace(s, revision=2) if s.song_id == 'c' else s
                                                       for s in inv.songs))
        s = view_of(changed).backup('perf')
        self.assertFalse(s['songs'][0]['current'])
        self.assertEqual(s['removable']['covered_by_this_backup_bytes'], 0)
        self.assertIsNone(view_of(changed).backup('perf')['review'])
        failed = inventory(receipts=(receipt('x', {'c': 1}, status='failed', closure=('sha256:c', 'sha256:csrc')),))
        self.assertIsNone(view_of(failed).backup('x')['removable'])
        self.assertIsNone(view_of(failed).backup('x')['review'])

    def test_every_figure_is_recomputed_from_the_current_inventory_before_a_removal(self):
        inv = self.inv()
        rv = R.plan(inv, R.ARCHIVE, ['c'])
        later = dataclasses.replace(inv, receipts=())            # the evidence is gone: the review is no longer true
        self.assertEqual(R.revalidate(later, R.ARCHIVE, ['c'], rv.review_id, acknowledged=True), R.REVIEW_STALE)
        self.assertIsNone(R.revalidate(inv, R.ARCHIVE, ['c'], rv.review_id, acknowledged=True))

    def test_the_preview_describes_what_would_be_removed(self):
        from cue.controller.storage_capability import StorageProvider
        prov = StorageProvider(view_of(self.inv()))
        text = prov.consequences('storage.archive', {'entity_ids': ['c']})
        self.assertIn('freeing 1300 bytes', text)
        self.assertIn('editing', text)
        self.assertIn('Not covered by a verified backup', text)


if __name__ == '__main__':
    unittest.main()
