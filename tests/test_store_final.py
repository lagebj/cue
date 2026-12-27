"""PR 28 final targeted remediation: F01c, F03b and F06c.

F01c  recovery accounts for EVERY unresolved transaction: the nature of an uncertainty never depends on which pending
      intent sorts first. An unconfirmed selection is not operationally ready, however it was prepared or inspected.
F03b  retained content belongs to its RECORDED category: an identity discovered while ingesting is resolved against the
      catalog and its growth admitted there before anything is published.
F06c  an integrity observation is a fact about content or a manifest, not about the operation that made it: it
      invalidates every dependent prepared build whatever the operation then does.
Real files on a real temporary filesystem. Fault injection and killed processes are software evidence, not power-loss
evidence (A21, A22 NOT RUN)."""
import errno
import os
import unittest
from dataclasses import replace
from unittest import mock

from cue.store import errors as E
from cue.store import fsio
from cue.store import layout as L
from cue.store.errors import StoreError
from cue.store.store import Store
from tests.storerig import Hook, Rig, audio, baseline, one_cue_song, rd, second_build, sha
from tests import test_store_admission_peak as _peak
from tests.test_store_admission_peak import MIB, RESERVE, Base as AdmissionBase, policy
from tests.test_store_readiness import Base as ReadyBase, flip, row

EIO = errno.EIO


def txn_ids(store_cls, ids):
    """Deterministic transaction identifiers: the nth transaction of the store gets ids[n]."""
    it = iter(ids)
    original = store_cls._begin

    def _begin(self):
        txn = next(it)
        sdir = self._p(L.STAGING, txn)
        os.mkdir(sdir, 0o700)
        self.fault('staging.created')
        return txn, sdir
    return mock.patch.object(store_cls, '_begin', _begin), original


def uid(n):
    return f'00000000-0000-4000-8000-{n:012d}'


def failing_sync():
    return mock.patch('cue.store.fsio.fsync_dir', side_effect=OSError(EIO, 'EIO'))


# -- F01c ---------------------------------------------------------------------------------------------------------------
class MultipleIntentTests(unittest.TestCase):
    """Intents are named by transaction id; the order they are enumerated in is an accident of the identifiers."""

    def build(self, first='library', second='selection', ids=(uid(1), uid(2))):
        if getattr(self, '_ids_patch', None):
            self._ids_patch.stop()
            self._ids_patch = None
        self.hook = Hook()
        self.r = Rig(fault=self.hook)
        self.addCleanup(self.r.cleanup)
        self.b1 = baseline(self.r)
        self.b2 = second_build(self.r)
        st = self.r.store
        st.prepare(self.b1)
        st.prepare(self.b2)
        if getattr(self, '_ids_patch', None):
            self._ids_patch.stop()
        self._ids_patch, _ = txn_ids(Store, ids)
        self._ids_patch.start()
        self.addCleanup(self._ids_patch.stop)
        return st

    def leave_library_intent(self, st, seed=3):
        self.hook.arm('intent.clearing', EIO)
        st.commit_library(sources=[self.r.source(seed, f's{seed}.wav')])          # committed; its intent stays behind
        self.hook.disarm()

    def uncertain_selection(self, st, op):
        self.hook.arm('selection.renamed', EIO)
        with self.assertRaises(StoreError) as cm:
            op()
        self.assertEqual(cm.exception.code, E.COMMIT_UNCERTAIN)
        self.hook.disarm()

    def restart_with_failing_sync(self, st):
        st.close()
        with failing_sync():
            return self.r.reopen()

    def not_ready(self, st, bid=None):
        with self.assertRaises(StoreError) as cm:
            st.playback_plan(bid)
        self.assertEqual(cm.exception.code, E.PLAYBACK_NOT_READY)
        self.assertEqual(cm.exception.detail['state'], 'unreconciled')

    def pending(self):
        return sorted(os.listdir(os.path.join(self.r.root, L.PENDING)))

    def test_the_reviewed_scenario_a_library_intent_sorting_first_cannot_hide_selection_uncertainty(self):
        st = self.build(ids=(uid(1), uid(2)))                       # library intent sorts BEFORE the selection intent
        self.leave_library_intent(st)
        self.uncertain_selection(st, lambda: st.activate(self.b2, idle=True))
        self.assertEqual(self.pending(), [uid(1) + '.json', uid(2) + '.json'])
        st = self.restart_with_failing_sync(st)
        snap = st.snapshot()
        self.assertTrue(snap.unreconciled)
        self.assertTrue(st._uncertain['selection'] and st._uncertain['catalog'])     # BOTH kinds, simultaneously
        self.assertEqual(st.selection.active, self.b2)
        st.prepare()                                                # a successful integrity check ...
        self.not_ready(st)                                          # ... never overrides unresolved selection durability
        self.not_ready(st, self.b2)                                 # nor does naming it
        self.assertFalse(row(st, self.b2)['playback_ready'])

    def test_enumeration_order_does_not_matter(self):
        for ids in ((uid(1), uid(2)), (uid(2), uid(1))):
            with self.subTest(ids=ids):
                st = self.build(ids=ids)
                self.leave_library_intent(st)
                self.uncertain_selection(st, lambda: st.activate(self.b2, idle=True))
                st = self.restart_with_failing_sync(st)
                self.assertTrue(st._uncertain['selection'])
                st.prepare()
                self.not_ready(st)
                self.r.cleanup()

    def test_one_outstanding_catalog_intent_does_not_affect_playback(self):
        st = self.build()
        self.leave_library_intent(st)
        st = self.restart_with_failing_sync(st)
        self.assertTrue(st.snapshot().unreconciled)
        self.assertTrue(st._uncertain['catalog'] and not st._uncertain['selection'])
        st.prepare()
        self.assertEqual(len(st.playback_plan()), 2)                # the selection is confirmed: still playable
        with self.assertRaises(StoreError) as cm:
            st.commit_library(sources=[self.r.source(9)])
        self.assertEqual(cm.exception.code, E.STORE_UNRECONCILED)  # but nothing authoritative may be written

    def test_one_outstanding_selection_intent(self):
        for kind in ('activate', 'rollback'):
            with self.subTest(kind):
                st = self.build()
                if kind == 'rollback':
                    st.activate(self.b2, idle=True)
                    self.uncertain_selection(st, lambda: st.rollback(idle=True))
                else:
                    self.uncertain_selection(st, lambda: st.activate(self.b2, idle=True))
                st = self.restart_with_failing_sync(st)
                self.assertTrue(st._uncertain['selection'])
                st.prepare()
                self.not_ready(st)
                self.r.cleanup()

    def test_several_outstanding_catalog_intents_are_all_preserved_and_all_cleared_together(self):
        st = self.build(ids=(uid(1), uid(2), uid(3)))
        self.leave_library_intent(st, 3)
        self.leave_library_intent(st, 4)
        self.assertEqual(len(self.pending()), 2)
        st = self.restart_with_failing_sync(st)
        self.assertEqual(len(st._uncertain['txns']), 2)
        self.assertEqual(len(self.pending()), 2)                    # all the evidence stays
        st = self.r.reopen()                                        # the filesystem recovers
        self.assertEqual(self.pending(), [])
        self.assertFalse(st.snapshot().unreconciled)

    def test_several_outstanding_selection_intents(self):
        st = self.build(ids=(uid(1), uid(2), uid(3)))
        self.hook.arm('intent.clearing', EIO)
        st.activate(self.b2, idle=True)
        self.hook.arm('intent.clearing', EIO)
        st.rollback(idle=True)
        self.hook.disarm()
        self.assertEqual(len(self.pending()), 2)
        st = self.restart_with_failing_sync(st)
        self.assertTrue(st._uncertain['selection'])
        st.prepare()
        self.not_ready(st)

    def test_repeated_restarts_and_failed_reconciliation_keep_every_restriction(self):
        st = self.build()
        self.leave_library_intent(st)
        self.uncertain_selection(st, lambda: st.activate(self.b2, idle=True))
        for _ in range(2):
            st = self.restart_with_failing_sync(st)
            with failing_sync():
                with self.assertRaises(StoreError) as cm:
                    st.reconcile()
            self.assertEqual(cm.exception.code, E.COMMIT_UNCERTAIN)
            st.prepare()
            self.not_ready(st)
            self.assertEqual(len(self.pending()), 2)
            with self.assertRaises(StoreError):
                st.activate(self.b1, idle=True)                      # no silent activation of another performance
            self.assertEqual(st.selection.active, self.b2)

    def test_successful_reconciliation_restores_readiness_and_clears_every_intent(self):
        st = self.build()
        self.leave_library_intent(st)
        self.uncertain_selection(st, lambda: st.activate(self.b2, idle=True))
        st = self.restart_with_failing_sync(st)
        st.prepare()
        st.reconcile()                                              # healthy now
        self.assertEqual(self.pending(), [])
        self.assertFalse(st.snapshot().unreconciled)
        self.assertEqual(len(st.playback_plan()), 2)
        self.assertEqual(st.selection.active, self.b2)

    def test_an_unrelated_healthy_build_stays_inspectable(self):
        st = self.build()
        self.uncertain_selection(st, lambda: st.activate(self.b2, idle=True))
        st = self.restart_with_failing_sync(st)
        st.prepare(self.b1)
        self.assertEqual(len(st.playback_plan(self.b1)), 2)         # named, not selected
        self.not_ready(st)

    def test_the_in_process_uncertainty_is_widened_by_leftover_evidence_at_recovery(self):
        st = self.build()
        self.leave_library_intent(st)
        self.hook.arm('catalog.renamed', EIO)
        with self.assertRaises(StoreError):
            st.commit_library(sources=[self.r.source(5, 's5.wav')])     # an uncertain CATALOG commit, library intent behind
        self.hook.disarm()
        self.assertFalse(st._uncertain['selection'])
        with failing_sync():
            with self.assertRaises(StoreError):
                st.reconcile()
        self.assertFalse(st._uncertain['selection'])
        st.reconcile()
        self.assertFalse(st.snapshot().unreconciled)


# -- F03b ---------------------------------------------------------------------------------------------------------------
class Trip(Hook):
    """Changes the (simulated) free-space reading when a boundary is announced."""

    def __init__(self, at, action):
        super().__init__()
        self.at, self.action = at, action

    def __call__(self, name):
        if name == self.at:
            self.action()
        super().__call__(name)


class DiscoveredIdentityTests(AdmissionBase):
    """The source names no digest: the identity is discovered while ingesting. The category that owns the content is
    the RECORDED one, whatever the caller asked for, and its growth is admitted before anything is published."""
    SIZE = 2 * MIB
    retain = _peak.RepairAdmissionTests.retain
    damage = _peak.RepairAdmissionTests.damage
    limits = _peak.RepairAdmissionTests.limits
    used = _peak.RepairAdmissionTests.used

    def blind(self, name='again.wav', seed=7):
        return self.r.source(seed, name, n=self.SIZE)                     # no expected digest

    def refused_unpublished(self, srcs, category, d, reason='CATEGORY_CEILING_EXCEEDED'):
        gen, objs = self.snap()
        self.used('created')
        usage = dict(self.led.usage())
        with self.assertRaises(StoreError) as cm:
            self.s.commit_library(sources=srcs, category=category)
        self.assertEqual(cm.exception.code, E.STORAGE_REFUSED)
        self.assertIn(reason, cm.exception.detail['reasons'])
        self.assertEqual(self.snap(), (gen, objs))                        # catalog generation and objects unchanged
        self.assertNotIn('object.publish', self.hook.log)                 # NO final publication was attempted
        self.assertEqual(os.listdir(os.path.join(self.r.root, L.STAGING)), [])
        self.assertEqual(os.listdir(os.path.join(self.r.root, L.PENDING)), [])
        self.assertEqual(self.led.pending()[0], 0)                        # reservations settled
        self.shared.collect()
        self.assertEqual(self.led.usage(), self.s.usage_by_category())    # and the ledger equals the filesystem
        self.assertEqual(self.led.usage().get('created', 0), usage.get('created', 0))

    def test_the_reviewed_scenario_a_missing_object_submitted_blind_as_another_category_is_refused(self):
        self.make()
        d, _ = self.retain()
        self.damage(d, 'missing')
        self.limits(created=128 * 1024)
        self.hook.log.clear()
        self.refused_unpublished([self.blind()], 'published', d)
        self.assertFalse(os.path.exists(self.s.objects.path(d)))            # still missing, still reported

    def test_every_kind_of_damage_is_charged_to_the_recorded_category_when_discovered(self):
        for how in ('missing', 'truncated'):
            with self.subTest(how):
                self.make()
                d, _ = self.retain()
                self.damage(d, how)
                self.limits(created=128 * 1024)
                self.hook.log.clear()
                self.refused_unpublished([self.blind()], 'published', d)
                self.r.cleanup()

    def test_with_and_without_a_declared_digest_the_outcome_is_the_same(self):
        for declared in (True, False):
            with self.subTest(declared=declared):
                self.make()
                d, with_digest = self.retain()
                self.damage(d, 'missing')
                self.limits(created=128 * 1024)
                self.hook.log.clear()
                self.refused_unpublished([with_digest if declared else self.blind()], 'published', d)
                self.r.cleanup()

    def test_matching_requested_and_recorded_categories(self):
        self.make()
        d, _ = self.retain()
        self.damage(d, 'missing')
        self.limits(created=128 * 1024)
        self.hook.log.clear()
        self.refused_unpublished([self.blind()], 'created', d)

    def test_a_same_size_corrupt_object_needs_no_final_growth_whatever_the_ceiling(self):
        self.make()
        d, _ = self.retain()
        self.damage(d, 'corrupt')
        used = self.used('created')
        self.limits(created=used + 64 * 1024)
        self.s.commit_library(sources=[self.blind()], category='published')
        self.assertIsNone(self.s.objects.verify(d, self.SIZE))
        self.shared.collect()
        self.assertEqual(self.led.usage(), self.s.usage_by_category())
        self.assertEqual(self.s.catalog.objects[d].category, 'created')    # the caller did not reclassify it

    def test_a_sparse_object_is_measured_by_the_production_contract_and_so_needs_no_growth(self):
        # the shared measure (fsio.physical_bytes, as the cache) charges max(allocated, logical size): a same-size sparse
        # file is already accounted in full, so replacing it grows nothing; the staged copy still needs temporary room
        self.make()
        d, _ = self.retain()
        self.damage(d, 'sparse')
        p = self.s.objects.path(d)
        self.assertEqual(fsio.physical_bytes(p), max(os.lstat(p).st_blocks * 512, os.lstat(p).st_size))
        used = self.used('created')
        self.limits(created=used + 64 * 1024, temporary=64 * 1024)
        self.hook.log.clear()
        self.refused_unpublished([self.blind()], 'published', d)
        self.limits(created=used + 64 * 1024)
        self.s.commit_library(sources=[self.blind()], category='published')
        self.assertIsNone(self.s.objects.verify(d, self.SIZE))

    def test_intact_duplicate_content_costs_no_final_growth(self):
        self.make()
        d, _ = self.retain()
        used = self.used('created')
        self.limits(created=used + 64 * 1024)
        self.s.commit_library(sources=[self.blind()], category='published')
        self.assertEqual(self.s.catalog.objects[d].category, 'created')
        self.assertEqual(len(os.listdir(os.path.join(self.r.root, L.OBJECTS))),
                         len({n for n in os.listdir(os.path.join(self.r.root, L.OBJECTS))}))

    def test_insufficient_filesystem_reserve_after_the_identity_is_discovered(self):
        self.make()
        d, _ = self.retain()
        self.damage(d, 'missing')
        self.hook = Trip('intent2.written', lambda: setattr(self.fs, 'available', RESERVE + 64 * 1024))
        self.s.fault = self.s.objects.fault = self.hook
        gen, objs = self.snap()
        with self.assertRaises(StoreError) as cm:
            self.s.commit_library(sources=[self.blind()], category='published')
        self.assertEqual(cm.exception.code, E.STORAGE_REFUSED)
        self.assertNotIn('object.publish', self.hook.log)
        self.assertEqual(self.snap(), (gen, objs))
        self.assertEqual(self.led.pending()[0], 0)

    def test_success_when_every_limit_permits(self):
        self.make()
        d, _ = self.retain()
        self.damage(d, 'missing')
        used = self.used('created')
        self.limits(created=used + self.SIZE + 256 * 1024)
        self.s.commit_library(sources=[self.blind()], category='published')
        self.assertIsNone(self.s.objects.verify(d, self.SIZE))
        self.shared.collect()
        self.assertEqual(self.led.usage(), self.s.usage_by_category())
        self.assertGreaterEqual(self.led.usage()['created'], used + self.SIZE)       # the growth is the owner's
        self.assertFalse(self.led.unresolved())

    def test_several_sources_discovering_the_same_digest_are_counted_once(self):
        self.make()
        d, _ = self.retain()
        self.damage(d, 'missing')
        used = self.used('created')
        self.limits(created=used + self.SIZE + 256 * 1024)                    # room for ONE copy, not two
        self.s.commit_library(sources=[self.blind('one.wav'), self.blind('two.wav')], category='published')
        self.assertIsNone(self.s.objects.verify(d, self.SIZE))
        self.shared.collect()
        self.assertEqual(self.led.usage(), self.s.usage_by_category())

    def test_a_mixed_transaction_is_refused_whole_before_anything_is_published(self):
        self.make()
        d, _ = self.retain()
        self.damage(d, 'missing')
        self.limits(created=128 * 1024)
        novel = self.r.source(9, 'novel.wav', n=64 * 1024)
        self.hook.log.clear()
        self.refused_unpublished([novel, self.blind()], 'published', d)

    def test_a_mixed_transaction_succeeds_when_it_fits(self):
        self.make()
        d, _ = self.retain()
        self.damage(d, 'missing')
        used = self.used('created')
        self.limits(created=used + self.SIZE + 256 * 1024)
        before = set(os.listdir(os.path.join(self.r.root, L.OBJECTS)))
        self.s.commit_library(sources=[self.r.source(9, 'novel.wav', n=64 * 1024), self.blind()], category='published')
        after = set(os.listdir(os.path.join(self.r.root, L.OBJECTS)))
        self.assertEqual(len(after - before), 2)                              # the novel one and the repaired one
        self.assertIn(d, after)
        self.shared.collect()
        self.assertEqual(self.led.usage(), self.s.usage_by_category())


# -- F06c ---------------------------------------------------------------------------------------------------------------
class ObservationTests(ReadyBase):
    """Whatever operation discovers damage, and whatever that operation then does, every dependent prepared build stops
    being playable. Preparation is restored only by a fresh preparation."""

    def setUp(self):
        super().setUp()
        st = self.r.store
        self.b2 = second_build(self.r)
        st.commit_library(sources=[self.r.source(8, 'x.wav')],
                          edit=lambda lib, new: _with_other(lib, new[0].asset_id))
        self.b3 = st.publish_build('other')                         # shares nothing with b1 and b2
        for b in (self.b1, self.b2, self.b3):
            st.prepare(b)
            self.assertEqual(len(st.playback_plan(b)) > 0, True)

    def assert_invalid(self, *builds, state='damaged'):
        st = self.r.store
        for b in builds:
            self.refused(st, state, b)
            self.assertFalse(row(st, b)['playback_ready'])               # snapshot and plan agree

    def assert_still_ready(self, *builds):
        for b in builds:
            self.assertGreater(len(self.r.store.playback_plan(b)), 0)
            self.assertTrue(row(self.r.store, b)['playback_ready'])

    def test_a_refused_publication_that_finds_damage_invalidates_the_prepared_builds(self):
        st = self.r.store
        flip(self.obj(1))                                                # same size: only hashing can see it
        with self.assertRaises(StoreError) as cm:
            st.publish_build('show')
        self.assertEqual(cm.exception.code, E.INTEGRITY_FAILED)
        self.assert_invalid(self.b1, self.b2)
        self.assert_still_ready(self.b3)

    def test_a_refused_repair_that_finds_damage_invalidates_the_prepared_builds(self):
        ctx = RepairRefusal()
        ctx.make()
        ctx.run(self)

    def test_a_refused_rollback_with_a_damaged_manifest_invalidates_that_build_only(self):
        st = self.r.store
        st.activate(self.b2, idle=True)                                  # previous = b1, both prepared
        p = os.path.join(self.r.root, L.BUILDS, self.b1 + '.json')
        os.chmod(p, 0o600)
        with open(p, 'ab') as f:
            f.write(b' ')
        with self.assertRaises(StoreError) as cm:
            st.rollback(idle=True)
        self.assertEqual(cm.exception.code, E.ACTIVATION_REFUSED)
        e = self.refused(st, 'damaged', self.b1)                          # a NAMED request is refused too
        self.assertIn(E.BUILD_CORRUPT, e.detail['reasons'])
        self.assert_still_ready(self.b2, self.b3)

    def test_damage_found_by_a_failed_activation_still_counts_when_the_operation_failed_for_another_reason(self):
        st = self.r.store
        flip(self.obj(1))
        with self.assertRaises(StoreError):
            st.activate(self.b2, idle=False)                              # refused before verification: nothing learned
        self.assert_still_ready(self.b1)                                  # no observation, no invalidation
        with self.assertRaises(StoreError):
            st.activate(self.b2, idle=True)
        self.assert_invalid(self.b1, self.b2)

    def test_repair_never_restores_preparation_and_verification_alone_does_not_either(self):
        st = self.r.store
        good = rd(self.obj(1))
        flip(self.obj(1))
        with self.assertRaises(StoreError):
            st.publish_build('show')
        self.assert_invalid(self.b1, self.b2)
        os.chmod(self.obj(1), 0o600)
        with open(self.obj(1), 'wb') as f:
            f.write(good)
        os.chmod(self.obj(1), 0o444)
        st.verify()                                                      # clears the observation ...
        self.assert_invalid(self.b1, self.b2, state='unverified')        # ... but is not preparation
        st.prepare(self.b1)
        self.assert_still_ready(self.b1)
        self.assert_invalid(self.b2, state='unverified')
        st.prepare(self.b2)
        self.assert_still_ready(self.b1, self.b2, self.b3)

    def test_a_cheaper_structural_inspection_cannot_hide_known_damage(self):
        st = self.r.store
        flip(self.obj(1))
        with self.assertRaises(StoreError):
            st.publish_build('show')
        st.recover()                                                      # size and presence only
        self.assert_invalid(self.b1, self.b2)
        self.assert_still_ready(self.b3)

    def test_an_unverifiable_object_is_not_reported_as_damaged(self):
        st = self.r.store
        target = self.obj(1)
        real = fsio.sha256_path

        def flaky(path, *a, **k):
            if path == target:
                raise OSError(EIO, 'EIO')
            return real(path, *a, **k)
        with mock.patch.object(fsio, 'sha256_path', flaky):
            with self.assertRaises(StoreError):
                st.prepare(self.b1)
        self.assert_invalid(self.b1, self.b2, state='unverified')         # not ready, but NOT 'damaged'
        e = self.refused(st, 'unverified', self.b1)
        self.assertIn('VERIFICATION_UNAVAILABLE', e.detail['reasons'])
        self.assertNotIn(E.OBJECT_CORRUPT, e.detail['reasons'])
        st.prepare(self.b1)                                              # the filesystem answers again
        self.assert_still_ready(self.b1)

    def test_known_damage_persists_through_a_restart_only_as_unverified_until_found_again(self):
        st = self.r.store
        flip(self.obj(1))
        with self.assertRaises(StoreError):
            st.publish_build('show')
        st = self.r.reopen()
        self.assert_invalid(self.b1, self.b2, state='unverified')         # memory of the process is gone; nothing prepared
        with self.assertRaises(StoreError):
            st.prepare(self.b1)
        self.assert_invalid(self.b1, self.b2)

    def test_playback_plan_adds_no_filesystem_access(self):
        st = self.r.store
        flip(self.obj(1))
        with self.assertRaises(StoreError):
            st.publish_build('show')
        with mock.patch('os.stat', side_effect=AssertionError), mock.patch('os.lstat', side_effect=AssertionError), \
                mock.patch('builtins.open', side_effect=AssertionError), mock.patch('os.listdir', side_effect=AssertionError):
            self.assert_still_ready_memory()

    def assert_still_ready_memory(self):
        st = self.r.store
        self.assertGreater(len(st.playback_plan(self.b3)), 0)
        with self.assertRaises(StoreError):
            st.playback_plan(self.b1)


def _with_other(lib, aid):
    from cue.domain.model import Setlist
    from tests.storerig import _with_song
    return _with_song(lib, one_cue_song('solo', 'Solo', aid)).with_setlist(Setlist('other', 'Other', ('solo',)))


class RepairRefusal:
    """Scenario B: a repair is submitted for a corrupt retained object and admission then refuses it."""

    def make(self):
        self.base = AdmissionBase()

    def run(self, test):
        a = self.base
        a.make()
        r = a.r
        test.addCleanup(r.cleanup)
        b1 = baseline(r)
        st = a.s
        st.prepare(b1)
        flip(st.objects.path(sha(audio(1))))
        a.led.policy = policy(temporary=1024)
        with test.assertRaises(StoreError) as cm:
            st.commit_library(sources=[replace(r.source(1, 'again.wav'), expected_digest=sha(audio(1)))])
        test.assertEqual(cm.exception.code, E.STORAGE_REFUSED)
        with test.assertRaises(StoreError) as pm:
            st.playback_plan(b1)
        test.assertEqual(pm.exception.code, E.PLAYBACK_NOT_READY)
        test.assertEqual(pm.exception.detail['state'], 'damaged')


if __name__ == '__main__':
    unittest.main()
