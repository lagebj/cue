"""PR 28 review finding F05: storage management is aligned with authoritative retention.

The management inventory is derived from the SAME retention graph the collector uses (`derive_roots`), so a song kept by
an inactive published build, a pin, an outstanding transaction or a reserved extension root is never offered as
archivable and its bytes are never reported reclaimable. Shared content is counted once (physical bytes, not logical
references). When the graph is not understood nothing is offered as reclaimable and the limitation is exposed. Everything
here is read-only, in memory and path-free; no removal executes (V4.3)."""
import json
import os
import unittest
from dataclasses import replace

from cue.domain.model import Setlist
from cue.storage import inventory as I
from cue.storage import review as R
from cue.store import errors as E
from cue.store import layout as L
from cue.store import schema as S
from cue.store.store import Store
from cue.store.view import inventory_from_snapshot, library_view, retention_understood, storage_view
from tests.storerig import Rig, add_songs_and_setlist, audio, baseline, one_cue_song, rd, second_build, sha
from tests.test_store_admission import cache_harness


def digest_key(seed):
    return 'sha256:' + sha(audio(seed))


class Base(unittest.TestCase):
    def setUp(self):
        self.r = Rig()
        self.addCleanup(self.r.cleanup)
        self.s = self.r.store
        self.b1 = baseline(self.r)                     # alpha (seed 1) and beta (seed 2) in 'show', b1 active

    def inv(self):
        return inventory_from_snapshot(self.s.snapshot())

    def archive_plan(self, *ids):
        return R.plan(self.inv(), R.ARCHIVE, list(ids))

    def drop_beta_from_the_editable_setlist_and_retire_its_build(self):
        """beta stays retained only by the OLD published build b1, which is no longer active or previous."""
        self.s.commit_library(edit=lambda lib, new: lib.with_setlist(Setlist('show', 'Show', ('alpha',))))
        b2 = self.s.publish_build('show')
        self.s.activate(b2, idle=True)
        b3 = self.s.publish_build('show')
        self.s.activate(b3, idle=True)                  # selection is now b3 (active) and b2 (previous)
        return b2, b3


class InactiveBuildRetentionTests(Base):
    def test_a_song_kept_only_by_an_inactive_published_build_is_not_archivable_and_reclaims_nothing(self):
        self.drop_beta_from_the_editable_setlist_and_retire_its_build()
        snap = self.s.snapshot()
        self.assertNotIn(self.b1, (snap.active, snap.previous))             # b1 is inactive
        self.assertNotIn('beta', next(x for x in snap.library.setlists if x.setlist_id == 'show').songs)
        self.assertEqual(self.s.references()[sha(audio(2))].count('build:' + self.b1), 1)   # the durable graph protects it
        inv = self.inv()
        beta = inv.song('beta')
        self.assertIn(I.IN_OTHER, I.protections(inv, beta))
        plan = self.archive_plan('beta')
        self.assertFalse(plan.items[0].eligible)
        self.assertEqual((plan.items[0].reclaimable_bytes, plan.freed_bytes), (0, 0))
        self.assertFalse(plan.executable)

    def test_the_management_views_agree_with_physical_collection(self):
        self.drop_beta_from_the_editable_setlist_and_retire_its_build()
        sv = storage_view(self.s, self.r.shared)
        beta = next(x for x in sv.entities()['songs'] if x['id'] == 'beta')
        self.assertEqual(beta['reclaimable_bytes'], 0)
        self.assertIn('used_by_other_setlist', beta['states'])
        before = self.s.objects.listing()[0]
        self.assertEqual(self.s.collect().objects_removed, 0)                  # and physical collection keeps it
        self.assertEqual(self.s.objects.listing()[0], before)
        self.assertEqual(sv.summary()['overview']['reclaimable_material_bytes'], 0)

    def test_several_inactive_builds_sharing_an_asset_count_it_once(self):
        b2 = second_build(self.r)
        b3 = self.s.publish_build('show')                                       # three builds, all holding alpha and beta
        inv = self.inv()
        d = digest_key(1)
        self.assertEqual(sum(1 for k in inv.assets if k == d), 1)               # one physical object
        self.assertEqual(I.usage_by_category(inv)['created'], sum(o.size for o in self.s.catalog.objects.values()))
        self.assertEqual(self.archive_plan('alpha').items[0].reclaimable_bytes, 0)

    def test_active_and_previous_keep_their_distinct_roles(self):
        b2 = second_build(self.r)
        self.s.activate(b2, idle=True)
        inv = self.inv()
        roles = {x.setlist_id: x.role for x in inv.setlists if x.setlist_id.startswith('build:')}
        self.assertEqual(roles, {f'build:{b2}': I.CURRENT, f'build:{self.b1}': I.PREVIOUS})


class NonEntityRootTests(Base):
    def add_solo(self):
        self.s.commit_library(sources=[self.r.source(5, 'solo.wav')],
                              edit=lambda lib, new: replace(lib, songs=lib.songs + (one_cue_song('solo', 'Solo', new[0].asset_id),)))

    def test_a_song_outside_every_root_is_the_baseline_reclaimable_case(self):
        self.add_solo()
        plan = self.archive_plan('solo')
        self.assertTrue(plan.items[0].eligible)
        self.assertGreater(plan.items[0].reclaimable_bytes, 0)

    def test_a_reserved_extension_root_keeps_shared_content_reclaimable_at_zero(self):
        self.add_solo()
        self.s.commit_library(extensions={('capture', 'c1'): [sha(audio(5))]})
        item = self.archive_plan('solo').items[0]
        self.assertEqual(item.reclaimable_bytes, 0)                              # the capture root keeps the bytes
        self.assertGreater(item.protected_bytes, 0)
        sv = storage_view(self.s, self.r.shared)
        self.assertEqual(next(x for x in sv.entities()['songs'] if x['id'] == 'solo')['reclaimable_bytes'], 0)

    def test_a_standalone_pin_keeps_the_content(self):
        self.add_solo()
        self.s.commit_library(pins_add=[sha(audio(5))])
        self.assertEqual(self.archive_plan('solo').items[0].reclaimable_bytes, 0)

    def test_a_pending_transaction_keeps_the_content_it_names(self):
        self.add_solo()
        self.s._intents = [S.Intent('0b6f4f4e-1f7a-4c77-9a0a-3f7b2f9c5a11', 'commit', 0, 0, (sha(audio(5)),))]
        self.s._publish_snapshot()
        self.assertEqual(self.archive_plan('solo').items[0].reclaimable_bytes, 0)

    def test_content_shared_with_a_protected_song_is_never_reclaimable_through_an_eligible_one(self):
        self.s.commit_library(sources=[self.r.source(1, 'again.wav')],
                              edit=lambda lib, new: replace(lib, songs=lib.songs + (one_cue_song('copy', 'Copy', new[0].asset_id),)))
        item = self.archive_plan('copy').items[0]                                 # same bytes as 'alpha', which is in a build
        self.assertEqual(item.reclaimable_bytes, 0)
        inv = self.inv()
        self.assertEqual(sum(1 for a in inv.assets if a == digest_key(1)), 1)      # one physical object, two references


class DegradedRetentionTests(Base):
    def test_unreadable_retention_metadata_exposes_the_limitation_instead_of_an_estimate(self):
        self.r.store.close()
        p = os.path.join(self.r.root, L.BUILDS, self.b1 + '.json')
        os.chmod(p, 0o600)
        with open(p, 'wb') as f:
            f.write(b'{}')
        st = self.r.reopen()
        snap = st.snapshot()
        self.assertEqual(retention_understood(snap), (False, (E.BUILD_CORRUPT,)))
        self.assertIsNone(inventory_from_snapshot(snap))
        sv = storage_view(st, self.r.shared)
        self.assertEqual(sv.entities()['available'], False)
        self.assertIsNone(sv.summary()['overview']['reclaimable_material_bytes'])
        self.assertIsNone(sv.summary()['overview']['protected_material_bytes'])
        self.assertIsNone(sv.review('archive', ['alpha']))
        lv = library_view(snap)
        self.assertFalse(lv['retention']['understood'])
        self.assertEqual(lv['retention']['uncertain_because'], [E.BUILD_CORRUPT])

    def test_an_unreconciled_commit_is_not_an_understood_retention_graph(self):
        from tests.storerig import Hook
        hook = Hook()
        r = Rig(fault=hook)
        self.addCleanup(r.cleanup)
        baseline(r)
        hook.arm('catalog.renamed')
        with self.assertRaises(Exception):
            r.store.commit_library(sources=[r.source(7)])
        self.assertIsNone(inventory_from_snapshot(r.store.snapshot()))
        r.store.reconcile()
        self.assertIsNotNone(inventory_from_snapshot(r.store.snapshot()))


class SharedCategoryTests(Base):
    def test_store_staging_is_temporary_and_never_cache_staging_and_nothing_is_counted_twice(self):
        cr = cache_harness(self)
        cr.import_and_activate({'01_a.wav': audio(3, 30000)})
        self.r.shared.register_cache(cr.store)
        residue = os.path.join(self.r.root, L.STAGING, L.new_id())
        os.makedirs(residue)
        with open(os.path.join(residue, 'x'), 'wb') as f:
            f.write(b'x' * 10000)
        self.r.shared.collect()
        usage = self.r.shared.ledger.usage()
        store_usage = self.s.usage_by_category()
        self.assertEqual(usage['usb_cache'], cr.store.usage())                      # the cache reports itself, once
        self.assertEqual(usage['temporary'], store_usage['temporary'])               # store staging stays temporary
        self.assertGreaterEqual(usage['temporary'], 10000)
        self.assertEqual(sum(usage.values()), cr.store.usage() + sum(store_usage.values()))
        sv = storage_view(self.s, self.r.shared)
        cats = {c['id']: c['bytes'] for c in sv.summary()['categories']}
        self.assertEqual(cats['usb_cache'], cr.store.usage())
        self.assertEqual(sv.summary()['overview']['disposable_technical_bytes'], usage['temporary'])


class PrivacyAndBoundsTests(Base):
    def test_operator_views_expose_no_paths_digests_or_store_identity(self):
        self.drop_beta_from_the_editable_setlist_and_retire_its_build()
        sv = storage_view(self.s, self.r.shared)
        blob = json.dumps([sv.summary(), sv.entities(), sv.review('archive', ['beta']), library_view(self.s.snapshot())],
                          default=str)
        for secret in (self.r.root, self.s.store_id, sha(audio(1)), sha(audio(2)), 'sha256:'):
            self.assertNotIn(secret, blob)

    def test_inspection_reads_only_memory(self):
        snap = self.s.snapshot()
        import unittest.mock as m
        with m.patch('os.listdir', side_effect=AssertionError('filesystem touched')), \
                m.patch('os.stat', side_effect=AssertionError('filesystem touched')), \
                m.patch('builtins.open', side_effect=AssertionError('filesystem touched')):
            inventory_from_snapshot(snap)
            library_view(snap)


if __name__ == '__main__':
    unittest.main()
