"""Operator-facing storage contracts: protection, reclaim review, backup coverage and the post-backup review
(ADR 0020, ADR 0031, spec 11.5, A48-A50, A105, A106). Pure functions over an in-memory inventory; SIMULATED."""
import dataclasses
import unittest

from cue.domain.model import Asset, Cue, ContentDigest, Layer, Library, Setlist, Song, SongRevision, Termination, Extent
from cue.storage import inventory as I
from cue.storage import review as R
from cue.storage.view import StorageView, categories
from cue.storage.policy import Policy
from tests.storagerig import inventory, make_ledger, receipt


def with_(inv, **kw):
    return dataclasses.replace(inv, **kw)


class StatesAndProtectionTests(unittest.TestCase):
    def test_a_song_in_the_current_performance_is_protected_and_not_eligible(self):
        inv = inventory()
        st = I.song_states(inv, inv.song('a'))
        self.assertIn(I.IN_CURRENT, st)
        self.assertNotIn(I.ELIGIBLE, st)

    def test_previous_performance_other_setlist_pinned_and_in_use_each_protect(self):
        inv = inventory(setlists=(I.SetlistEntry('p', 'P', ('a',), I.PREVIOUS), I.SetlistEntry('o', 'O', ('b',), None)),
                        songs=(I.SongEntry('a', 'A', 1, {}), I.SongEntry('b', 'B', 1, {}),
                               I.SongEntry('c', 'C', 1, {}, pinned=True), I.SongEntry('d', 'D', 1, {}, in_use=True),
                               I.SongEntry('e', 'E', 1, {})))
        want = {'a': I.IN_PREVIOUS, 'b': I.IN_OTHER, 'c': I.PINNED, 'd': I.IN_USE}
        for sid, state in want.items():
            self.assertIn(state, I.song_states(inv, inv.song(sid)), sid)
        self.assertIn(I.ELIGIBLE, I.song_states(inv, inv.song('e')))

    def test_kept_for_editing_is_reported_and_is_not_a_protection(self):
        inv = inventory()
        st = I.song_states(inv, inv.song('c'))
        self.assertIn(I.KEPT, st)
        self.assertIn(I.ELIGIBLE, st)      # the operator may still archive it: nothing is retained by age or heuristics

    def test_archived_is_a_record_without_local_bytes(self):
        inv = inventory(songs=(I.SongEntry('x', 'X', 1, {}, archived=True),))
        self.assertEqual(I.song_states(inv, inv.song('x')), (I.ARCHIVED,))


class BackupCoverageTests(unittest.TestCase):
    def cov(self, *receipts, rev=1):
        inv = inventory(receipts=receipts)
        inv = with_(inv, songs=tuple(dataclasses.replace(s, revision=rev) if s.song_id == 'c' else s for s in inv.songs))
        return I.coverage(inv, inv.song('c'))

    def test_a_full_backup_covers_playback_and_editing(self):
        c = self.cov(receipt(closure=('sha256:c', 'sha256:csrc')))
        self.assertEqual((c['state'], c['covers_editing'], c['unbacked_roles']), (I.BACKED_UP, True, ()))

    def test_a_performance_backup_is_never_presented_as_a_full_backup(self):
        c = self.cov(receipt(profile='performance', closure=('sha256:c',)))
        self.assertEqual((c['state'], c['covers_editing'], c['unbacked_roles']),
                         (I.PARTLY_BACKED_UP, False, (I.EDITABLE,)))

    def test_failed_interrupted_cancelled_and_unverified_receipts_never_count(self):
        for status in ('failed', 'interrupted', 'cancelled', 'unverified'):
            c = self.cov(receipt(status=status, closure=('sha256:c', 'sha256:csrc')))
            self.assertEqual(c['state'], I.NOT_BACKED_UP, status)

    def test_a_modified_revision_does_not_inherit_earlier_evidence(self):
        c = self.cov(receipt(closure=('sha256:c', 'sha256:csrc')), rev=2)
        self.assertEqual((c['state'], c['receipt']), (I.CHANGED, None))

    def test_a_receipt_that_names_other_digests_covers_nothing_of_this_song(self):
        self.assertEqual(self.cov(receipt(closure=('sha256:zzz',)))['state'], I.NOT_BACKED_UP)


class ReclaimReviewTests(unittest.TestCase):
    def test_protected_material_cannot_be_selected_for_removal(self):
        inv = inventory()
        p = R.plan(inv, R.ARCHIVE, ['a'])
        self.assertFalse(p.executable)
        self.assertEqual(p.items[0].protected_by, (I.IN_CURRENT,))
        self.assertEqual(R.revalidate(inv, R.ARCHIVE, ['a'], p.review_id), R.ASSET_REFERENCED)

    def test_a_shared_asset_is_not_reclaimed_while_another_song_still_needs_it(self):
        inv = inventory()                     # b shares 400 bytes with protected a
        p = R.plan(inv, R.ARCHIVE, ['b'])
        self.assertEqual(p.items[0].reclaimable_bytes, 200)    # only b's own asset
        self.assertEqual(p.freed_bytes, 200)
        self.assertTrue(p.executable)

    def test_batch_selection_does_not_double_count_a_shared_asset(self):
        inv = inventory(setlists=(I.SetlistEntry('show', 'Show', (), I.CURRENT),))     # a and b both free
        a, b, both = (R.plan(inv, R.ARCHIVE, ids) for ids in (['a'], ['b'], ['a', 'b']))
        self.assertEqual((a.items[0].reclaimable_bytes, b.items[0].reclaimable_bytes), (100, 200))   # shared: not alone
        self.assertEqual(both.freed_bytes, 100 + 200 + 400)       # the shared 400 once, and only because both go
        self.assertLess(both.freed_bytes, 500 + 600)              # not the sum of the logical sizes

    def test_a_removal_frees_only_what_nothing_else_holds(self):
        inv = inventory(setlists=(I.SetlistEntry('show', 'Show', (), I.CURRENT),))
        self.assertEqual(R.plan(inv, R.ARCHIVE, ['a']).freed_bytes, 100)      # b keeps the shared 400

    def test_the_review_selects_nothing_and_offers_no_default_action(self):
        v = R.plan(inventory(), R.ARCHIVE, ['b']).view()
        self.assertEqual((v['preselected'], v['default_action']), ([], None))

    def test_malformed_selections_are_refused(self):
        inv = inventory()
        for sel in ([], ['a', 'a'], ['nope'], list('abcdefghijklmnopq'), 'a', None):
            self.assertIsNone(R.plan(inv, R.ARCHIVE, sel), sel)
        self.assertIsNone(R.plan(inv, 'delete_everything', ['b']))

    def test_only_explicitly_disposable_candidates_are_removable_in_bulk(self):
        inv = inventory(drafts=(I.DraftEntry('t1', 'Take 1', {'sha256:c': I.EDITABLE}, disposable=False),
                                I.DraftEntry('k1', 'Candidate', {'sha256:b': I.EDITABLE}, disposable=True),
                                I.DraftEntry('u1', 'Playing candidate', {}, disposable=True, in_use=True)))
        self.assertEqual(R.plan(inv, R.REMOVE, ['t1']).items[0].protected_by, ('retained_take',))
        self.assertTrue(R.plan(inv, R.REMOVE, ['k1']).executable)
        self.assertEqual(R.plan(inv, R.REMOVE, ['u1']).items[0].protected_by, ('currently_in_use',))

    def test_an_asset_held_by_a_retained_take_is_not_freed_by_removing_a_candidate(self):
        inv = inventory(drafts=(I.DraftEntry('t1', 'Take', {'sha256:b': I.EDITABLE}, disposable=False),
                                I.DraftEntry('k1', 'Candidate', {'sha256:b': I.EDITABLE}, disposable=True)))
        self.assertEqual(R.plan(inv, R.REMOVE, ['k1']).freed_bytes, 0)

    def test_operations_are_kind_specific(self):
        inv = inventory(drafts=(I.DraftEntry('k1', 'Candidate', {}, disposable=True),))
        self.assertIsNone(R.plan(inv, R.REMOVE, ['b']))
        self.assertIsNone(R.plan(inv, R.ARCHIVE, ['k1']))


class RevalidationTests(unittest.TestCase):
    def setUp(self):
        self.inv = inventory(receipts=(receipt('r1', {'c': 1}, closure=('sha256:c', 'sha256:csrc')),))
        self.p = R.plan(self.inv, R.ARCHIVE, ['c'])

    def test_an_unchanged_review_revalidates(self):
        self.assertIsNone(R.revalidate(self.inv, R.ARCHIVE, ['c'], self.p.review_id))

    def test_each_kind_of_change_invalidates_the_review(self):
        changes = {
            'revision': with_(self.inv, revision=2),
            'song revised': with_(self.inv, songs=tuple(dataclasses.replace(s, revision=2) if s.song_id == 'c' else s
                                                         for s in self.inv.songs)),
            'now protected': with_(self.inv, setlists=self.inv.setlists + (I.SetlistEntry('n', 'N', ('c',), None),)),
            'backup lost': with_(self.inv, receipts=()),
            'backup downgraded': with_(self.inv, receipts=(receipt('r1', {'c': 1}, profile='performance',
                                                                   closure=('sha256:c',)),)),
            'reference added': with_(self.inv, drafts=(I.DraftEntry('d', 'D', {'sha256:c': I.EDITABLE}, True),)),
        }
        for name, inv in changes.items():
            self.assertIn(R.revalidate(inv, R.ARCHIVE, ['c'], self.p.review_id),
                          (R.REVIEW_STALE, R.ASSET_REFERENCED), name)

    def test_a_different_review_id_or_selection_is_stale_or_invalid(self):
        self.assertEqual(R.revalidate(self.inv, R.ARCHIVE, ['c'], 'f' * 32), R.REVIEW_STALE)
        self.assertEqual(R.revalidate(self.inv, R.ARCHIVE, ['zzz'], self.p.review_id), R.SELECTION_INVALID)

    def test_confirmation_never_overrides_a_protection(self):
        inv = with_(self.inv, setlists=self.inv.setlists + (I.SetlistEntry('n', 'N', ('c',), I.CURRENT),))
        p = R.plan(inv, R.ARCHIVE, ['c'])
        self.assertEqual(R.revalidate(inv, R.ARCHIVE, ['c'], p.review_id, acknowledged=True), R.ASSET_REFERENCED)


class UnbackedAcknowledgementTests(unittest.TestCase):
    def test_removal_without_a_verified_backup_needs_the_separate_acknowledgement(self):
        inv = inventory()
        p = R.plan(inv, R.ARCHIVE, ['c'])
        self.assertTrue(p.requires_acknowledgement)
        self.assertEqual(p.items[0].backup, I.NOT_BACKED_UP)
        self.assertEqual(R.revalidate(inv, R.ARCHIVE, ['c'], p.review_id), R.ACK_REQUIRED)
        self.assertIsNone(R.revalidate(inv, R.ARCHIVE, ['c'], p.review_id, acknowledged=True))

    def test_an_imported_only_song_needs_only_the_single_confirmation(self):
        inv = inventory()
        p = R.plan(inv, R.ARCHIVE, ['b'])             # b is imported audio whose originals stay on the import stick
        self.assertFalse(p.requires_acknowledgement)
        self.assertEqual(p.items[0].backup, I.NOT_BACKED_UP)       # still reported honestly as not backed up
        self.assertIsNone(R.revalidate(inv, R.ARCHIVE, ['b'], p.review_id))

    def test_a_performance_backup_leaves_the_editing_material_unbacked(self):
        inv = inventory(receipts=(receipt(profile='performance', closure=('sha256:c',)),))
        p = R.plan(inv, R.ARCHIVE, ['c'])
        self.assertTrue(p.requires_acknowledgement)
        self.assertEqual(p.items[0].unbacked_roles, (I.EDITABLE,))
        self.assertIn('editing', p.items[0].capabilities_lost)

    def test_a_full_backup_needs_no_acknowledgement_but_still_names_what_would_be_lost(self):
        inv = inventory(receipts=(receipt(closure=('sha256:c', 'sha256:csrc')),))
        p = R.plan(inv, R.ARCHIVE, ['c'])
        self.assertFalse(p.requires_acknowledgement)
        self.assertEqual(p.items[0].capabilities_lost, ('editing', 'playback'))

    def test_changing_the_backup_evidence_changes_the_review_identity(self):
        a = R.plan(inventory(), R.ARCHIVE, ['c']).review_id
        b = R.plan(inventory(receipts=(receipt(closure=('sha256:c', 'sha256:csrc')),)), R.ARCHIVE, ['c']).review_id
        self.assertNotEqual(a, b)


class PostBackupReviewTests(unittest.TestCase):
    def inv(self, **kw):
        return inventory(receipts=(receipt(closure=('sha256:c', 'sha256:csrc'), media_safe_to_remove=True, **kw),))

    def test_a_verified_backup_offers_an_optional_review_and_deletes_nothing(self):
        inv = self.inv()
        s = R.backup_summary(inv, 'r1')
        self.assertEqual((s['offer'], s['dismissable'], s['preselected'], s['default_action']),
                         ('review_material_for_removal', True, [], None))
        self.assertEqual((s['profile'], s['target'], s['exported_bytes'], s['verified']), ('full', 'BACKUP-USB', 1300, True))
        self.assertEqual(s['removable']['covered_by_this_backup_bytes'], 1300)
        self.assertEqual(s['removable']['not_covered_by_this_backup_bytes'], 0)
        self.assertTrue(s['safe_to_remove_media'])
        self.assertEqual(s['media'], 'not_rechecked')
        self.assertEqual(len(inv.songs), 3)           # the summary is a pure read; the inventory is unchanged

    def test_failed_or_unverified_backups_create_no_eligibility_and_no_offer(self):
        for status in ('failed', 'interrupted', 'cancelled', 'unverified'):
            inv = inventory(receipts=(receipt(status=status, closure=('sha256:c', 'sha256:csrc'),
                                              media_safe_to_remove=True),))
            s = R.backup_summary(inv, 'r1')
            self.assertEqual((s['offer'], s['removable'], s['safe_to_remove_media']), (None, None, False), status)
            self.assertIsNone(R.review_from_receipt(inv, 'r1'))

    def test_protected_songs_in_the_backup_stay_protected_and_free_nothing(self):
        inv = inventory(receipts=(receipt('r1', {'a': 1, 'c': 1}, closure=('sha256:a', 'sha256:shared', 'sha256:c',
                                                                           'sha256:csrc')),))
        p = R.review_from_receipt(inv, 'r1')
        by = {i.entity_id: i for i in p.items}
        self.assertFalse(by['a'].eligible)
        self.assertEqual(by['a'].protected_by, (I.IN_CURRENT,))
        self.assertEqual(p.freed_bytes, 0)          # not executable as a whole: nothing is claimed as freed
        self.assertEqual(p.eligible_subset_bytes, 1300)   # information only; needs a new review of that selection
        self.assertEqual(by['a'].reclaimable_bytes, 0)
        self.assertEqual(by['a'].protected_bytes, by['a'].total_bytes)
        self.assertFalse(p.executable)

    def test_songs_modified_since_the_backup_are_not_in_its_review(self):
        inv = self.inv()
        inv = with_(inv, songs=tuple(dataclasses.replace(s, revision=2) if s.song_id == 'c' else s for s in inv.songs))
        self.assertIsNone(R.review_from_receipt(inv, 'r1'))
        self.assertFalse(R.backup_summary(inv, 'r1')['songs'][0]['current'])

    def test_a_performance_backup_says_it_preserves_playback_only(self):
        inv = inventory(receipts=(receipt(profile='performance', closure=('sha256:c',)),))
        self.assertEqual(R.backup_summary(inv, 'r1')['preserves'], 'playback only')
        p = R.review_from_receipt(inv, 'r1')
        self.assertTrue(p.requires_acknowledgement)

    def test_unknown_receipt(self):
        self.assertIsNone(R.backup_summary(inventory(), 'zzz'))


class ViewTests(unittest.TestCase):
    def view(self, inv=None, used_pm=300):
        led, *_ = make_ledger(used_pm=used_pm, reserve=1)
        inv = inv or inventory()
        led.set_usage({'created': 2000, 'usb_cache': 5000})
        return StorageView(led, lambda: inv, lambda: {'temporary': 1000, 'disposable': 800}), led

    def test_categories_never_count_a_byte_twice(self):
        v, led = self.view()
        s = v.summary()
        by = {c['id']: c['bytes'] for c in s['categories']}
        self.assertEqual(by['usb_cache'] + by['temporary'], 5000)       # temporary inside the cache is shown once
        self.assertEqual(s['overview']['cue_managed_bytes'], 2000 + 5000)

    def test_usage_outside_cue_is_reported_and_is_never_reclaimable_through_cue(self):
        v, led = self.view()
        o = v.summary()['overview']
        self.assertEqual(o['outside_cue_bytes'], o['used_bytes'] - 7000)
        self.assertIs(o['outside_cue_reclaimable'], False)

    def test_protected_and_reclaimable_material_are_physical_set_based_figures(self):
        v, _ = self.view()
        o = v.summary()['overview']
        self.assertEqual(o['protected_material_bytes'], 500)            # a + the shared asset, once
        self.assertEqual(o['reclaimable_material_bytes'], 200 + 1300)   # b's own, and c with its source

    def test_all_distinct_quantities_are_present(self):
        v, _ = self.view()
        o = v.summary()['overview']
        for k in ('capacity_bytes', 'free_bytes', 'protected_reserve_bytes', 'pending_reservation_bytes',
                  'available_for_new_work_bytes', 'protected_material_bytes', 'reclaimable_material_bytes',
                  'outside_cue_bytes', 'disposable_technical_bytes'):
            self.assertIn(k, o)
        self.assertEqual(o['disposable_technical_bytes'], 800)

    def test_the_summary_with_unknown_storage_shows_unknown_never_a_healthy_zero(self):
        v, led = self.view()
        led.sampler._sample = None
        s = v.summary()
        self.assertEqual(s['indicator']['level'], 'UNKNOWN')
        self.assertIsNone(s['overview']['capacity_bytes'])
        self.assertIsNone(s['overview']['outside_cue_bytes'])
        self.assertFalse(s['admission']['new_work_possible'])

    def test_entities_speak_of_songs_and_never_of_paths_or_hashes(self):
        v, _ = self.view()
        e = v.entities()
        text = repr(e)
        self.assertNotIn('sha256', text)
        self.assertNotIn('/', text)
        self.assertEqual({s['id']: s['bytes'] for s in e['songs']}, {'a': 500, 'b': 600, 'c': 1300})
        self.assertIn(I.IN_CURRENT, next(s for s in e['songs'] if s['id'] == 'a')['states'])

    def test_entities_are_bounded(self):
        many = tuple(I.SongEntry(f's{i:03d}', f'S{i:03d}', 1, {}) for i in range(100))
        v, _ = self.view(inventory(songs=many))
        e = v.entities()
        self.assertEqual((len(e['songs']), e['total']['songs'], e['truncated']), (64, 100, True))

    def test_an_uncollected_inventory_is_reported_as_unavailable_not_empty(self):
        led, *_ = make_ledger()
        v = StorageView(led, lambda: None)
        self.assertEqual(v.entities()['available'], False)
        self.assertIsNone(v.review('archive', ['b']))
        self.assertIsNone(v.summary()['overview']['reclaimable_material_bytes'])

    def test_category_labels_are_operator_words(self):
        labels = {c.label for c in Policy.build(1).categories.values()}
        for want in ('Imported audio', 'Created songs and cues', 'Working drafts and retained takes',
                     'Published performances', 'Instrument library', 'Synthesis assets', 'AI models',
                     'Temporary and cache data'):
            self.assertIn(want, labels)


class DomainAdapterTests(unittest.TestCase):
    def test_inventory_is_derived_from_the_domain_library_with_shared_content_stored_once(self):
        h = lambda c: ContentDigest('sha256', c * 64)
        lib = Library(
            assets=(Asset('a1', 'one.wav', h('1')), Asset('a2', 'two.wav', h('2')), Asset('a1b', 'copy.wav', h('1'))),
            songs=(Song('s1', 'S1', (SongRevision('r1', (Cue('c1', None, Termination.NATURAL if hasattr(Termination, 'NATURAL') else list(Termination)[0],
                                                           (Layer('l1', 'a1', 'bus_a', list(Extent)[0]),)),)),)),
                   Song('s2', 'S2', (SongRevision('r1', (Cue('c1', None, list(Termination)[0],
                                                           (Layer('l1', 'a1b', 'bus_a', list(Extent)[0]),
                                                            Layer('l2', 'a2', 'bus_a', list(Extent)[0]))),)),))),
            setlists=(Setlist('show', 'Show', ('s1',)),))
        inv = I.from_library(lib, revision=7, sizes={'a1': 10, 'a2': 5, 'a1b': 10}, current='show')
        self.assertEqual(sorted(a.size for a in inv.assets.values()), [5, 10])
        self.assertEqual(I.usage_by_category(inv), {'created': 15})
        self.assertIn(I.IN_CURRENT, I.song_states(inv, inv.song('s1')))
        self.assertEqual(R.plan(inv, R.ARCHIVE, ['s2']).freed_bytes, 5)     # the shared asset stays for s1


if __name__ == '__main__':
    unittest.main()
