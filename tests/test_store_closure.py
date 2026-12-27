"""PR 28 closure review: F03c (every reservation of a failed operation reaches a terminal state, whatever their number and
wherever the failure happens) and F06d (an integrity observation made by the object layer reaches authoritative readiness
before any repair can fail). Software evidence only: fault injection is not power-loss evidence (A21/A22 NOT RUN)."""
import os
import unittest
from dataclasses import replace
from unittest import mock

from cue.storage.ledger import Request
from cue.store import errors as E
from cue.store import layout as L
from cue.store.errors import StoreError
from tests import test_store_admission_peak as _peak
from tests.storerig import Hook, audio, rd, sha
from tests.test_store_admission_peak import MIB, Base as AdmissionBase
from tests import test_store_final as _final
from tests.test_store_readiness import flip, row

SIZE = 2 * MIB


# -- F03c ---------------------------------------------------------------------------------------------------------------
class ReservationLifecycleTests(AdmissionBase):
    """A repaired object is retained by the OLD catalog: a failed transaction does not make it vanish, and its bytes are
    accounted under the category that owns them. Every reservation is settled; the operation's own error is reported."""
    retain = _peak.RepairAdmissionTests.retain
    damage = _peak.RepairAdmissionTests.damage
    limits = _peak.RepairAdmissionTests.limits
    used = _peak.RepairAdmissionTests.used
    SIZE = SIZE

    def blind(self, name='again.wav', seed=7):
        return self.r.source(seed, name, n=SIZE)

    def setUp(self):
        self.make()
        self.d, self.declared = self.retain()
        self.damage(self.d, 'missing')
        self.limits()

    def failing(self, srcs, boundary, category='published', nth=1, code=E.IO_FAILED):
        gen = self.s.catalog.generation
        fired = self.hook.fired
        self.hook.arm(boundary, nth=nth)
        with self.assertRaises(StoreError) as cm:             # an IndexError (or any secondary error) would escape here
            self.s.commit_library(sources=srcs, category=category)
        self.hook.disarm()
        self.assertEqual(cm.exception.code, code)
        self.assertEqual(self.hook.fired, fired + 1)
        self.assertEqual(self.s.catalog.generation, gen)                      # the old catalog stands
        self.assert_settled()
        return cm.exception

    def assert_settled(self):
        self.assertEqual(self.led.pending()[0], 0)                            # no reservation remains active
        self.assertEqual(os.listdir(os.path.join(self.r.root, L.STAGING)), [])
        self.assertEqual(os.listdir(os.path.join(self.r.root, L.PENDING)), [])

    def assert_reconciles(self):
        self.shared.collect()
        self.assertEqual(self.led.usage(), self.s.usage_by_category())        # ledger == filesystem
        self.assertFalse(self.led.unresolved())
        self.assertEqual(self.led.pending()[0], 0)

    def assert_still_usable(self):
        self.s.commit_library(sources=[self.r.source(3, 'later.wav', n=4096)])  # a further valid operation is possible
        self.assertEqual(self.led.pending()[0], 0)

    def test_the_reviewed_reproduction_no_index_error_no_leaked_reservation(self):
        self.failing([self.blind()], 'catalog.before')
        self.assertIsNone(self.s.objects.verify(self.d, SIZE))                # repaired content stays: it is retained
        self.assertGreaterEqual(self.led.usage().get('created', 0) + self.led.pending()[1].get('created', 0), SIZE)
        self.shared.collect()                                                 # collect() is not a substitute for settling
        self.assertEqual(self.led.pending()[0], 0)
        self.assert_reconciles()
        self.assert_still_usable()

    def test_one_reservation(self):
        self.failing([self.blind()], 'catalog.before', category='created')
        self.assertIsNone(self.s.objects.verify(self.d, SIZE))
        self.assert_reconciles()
        self.assert_still_usable()

    def test_multiple_initial_reservations(self):
        self.failing([self.declared], 'catalog.before')                       # repair planned for 'created' + request 'published'
        self.assertIsNone(self.s.objects.verify(self.d, SIZE))
        self.assert_reconciles()
        self.assert_still_usable()

    def test_dynamically_acquired_reservation_failing_before_object_publication(self):
        self.failing([self.blind()], 'object.publish')
        self.assertFalse(os.path.exists(self.s.objects.path(self.d)))         # nothing published; still missing
        self.assert_reconciles()
        self.assert_still_usable()

    def test_failure_after_the_rename_of_a_repair_but_before_the_fault_returns(self):
        self.failing([self.blind()], 'object.renamed')                        # the object IS on disk, untracked by the caller
        self.assertIsNone(self.s.objects.verify(self.d, SIZE))
        self.assert_reconciles()

    def test_failure_after_repair_before_the_directory_sync(self):
        self.failing([self.blind()], 'objects.durable')
        self.assertIsNone(self.s.objects.verify(self.d, SIZE))
        self.assert_reconciles()

    def test_failure_while_acquiring_an_additional_reservation(self):
        gen = self.s.catalog.generation
        real = self.shared.ledger.admit
        calls = []

        def admit(req):
            calls.append(req)
            if len(calls) == 2:                                           # the first (requested category) is admitted
                raise OSError(5, 'injected')
            return real(req)
        with mock.patch.object(self.shared.ledger, 'admit', admit):
            with self.assertRaises(StoreError) as cm:
                self.s.commit_library(sources=[self.blind()], category='published')
        self.assertEqual(cm.exception.code, E.IO_FAILED)
        self.assertEqual(self.s.catalog.generation, gen)
        self.assert_settled()
        self.assert_reconciles()
        self.assert_still_usable()

    def test_failure_after_one_additional_reservation_before_another(self):
        d2 = self.retain_in('published', seed=9)
        self.damage(d2, 'missing')
        real = self.shared.ledger.admit
        calls = []

        def admit(req):
            calls.append(req.category)
            if len(calls) == 3:                                           # requested + first discovered, then the second
                raise OSError(5, 'injected')
            return real(req)
        srcs = [self.blind(), self.r.source(9, 'nine.wav', n=SIZE)]
        gen = self.s.catalog.generation
        with mock.patch.object(self.shared.ledger, 'admit', admit):
            with self.assertRaises(StoreError) as cm:
                self.s.commit_library(sources=srcs, category='instruments')
        self.assertEqual(cm.exception.code, E.IO_FAILED)
        self.assertEqual(calls, ['instruments', 'created', 'published'])      # one added, the next failed
        self.assertEqual(self.s.catalog.generation, gen)
        self.assert_settled()
        self.assert_reconciles()
        self.assert_still_usable()

    def retain_in(self, category, seed):
        self.s.commit_library(sources=[self.r.source(seed, 'nine.wav', n=SIZE)], category=category)
        return sha(audio(seed, SIZE))

    def test_two_discovered_owners_failing_after_publication(self):
        d2 = self.retain_in('published', seed=9)
        self.damage(d2, 'missing')
        srcs = [self.blind(), self.r.source(9, 'nine.wav', n=SIZE)]
        self.failing(srcs, 'catalog.before', category='created')              # created is the request; published is added
        for d in (self.d, d2):
            self.assertIsNone(self.s.objects.verify(d, SIZE))
        self.assertEqual(self.led.usage().get('published', 0) >= SIZE
                         or self.led.pending()[1].get('published', 0) >= SIZE, True)
        self.assert_reconciles()
        self.assert_still_usable()

    def test_failure_after_an_expanded_reservation(self):
        other = self.retain_in('created', seed=11)
        self.damage(other, 'missing')
        srcs = [self.declared, self.r.source(11, 'eleven.wav', n=SIZE)]       # planned repair + a discovered one, same owner
        self.failing(srcs, 'catalog.before')
        for d in (self.d, other):
            self.assertIsNone(self.s.objects.verify(d, SIZE))
        self.assert_reconciles()

    def test_failure_before_catalog_publication_with_a_novel_object_in_the_mix(self):
        novel = self.r.source(13, 'novel.wav', n=64 * 1024)
        self.failing([novel, self.blind()], 'catalog.before')
        self.assertFalse(os.path.exists(self.s.objects.path(sha(audio(13, 64 * 1024)))))   # new, unreferenced: removed
        self.assertIsNone(self.s.objects.verify(self.d, SIZE))                             # retained: protected
        self.assert_reconciles()
        self.assert_still_usable()

    def test_an_intact_retained_object_is_never_removed_by_a_failure(self):
        self.s.commit_library(sources=[self.blind()], category='published')    # repaired and committed
        self.failing([self.blind()], 'catalog.before')                        # intact duplicate, then failure
        self.assertIsNone(self.s.objects.verify(self.d, SIZE))
        self.assert_reconciles()

    # -- F03e: the FIRST observation of a digest's pre-transaction state survives its repetitions ----------------------
    def assert_ledger_equals_disk_unreconciled(self):
        """No intervening collect(): what the ledger believes right after the failure is what is on disk."""
        self.assertEqual(self.led.usage().get('created', 0), self.s.usage_by_category().get('created', 0))
        self.assertFalse(self.led.unresolved())

    def assert_ceiling_enforced_afterwards(self):
        self.limits(created=self.used('created') + 3 * MIB // 2)           # room for less than another 2 MiB
        with self.assertRaises(StoreError) as cm:
            self.s.commit_library(sources=[self.r.source(21, 'more.wav', n=SIZE)], category='created')
        self.assertEqual(cm.exception.code, E.STORAGE_REFUSED)

    def test_duplicate_retained_repair_then_failure_counts_the_growth_once_and_keeps_the_object(self):
        self.limits(created=3 * MIB)
        self.failing([self.blind('one.wav'), self.blind('two.wav')], 'catalog.before')
        self.assertIsNone(self.s.objects.verify(self.d, SIZE))                # retained, repaired, protected
        self.assert_ledger_equals_disk_unreconciled()
        self.assertGreaterEqual(self.led.usage()['created'], SIZE)
        with self.assertRaises(StoreError) as cm:                             # the reviewed bypass: a second 2 MiB under 3 MiB
            self.s.commit_library(sources=[self.r.source(21, 'more.wav', n=SIZE)], category='created')
        self.assertEqual(cm.exception.code, E.STORAGE_REFUSED)
        self.assert_reconciles()

    def test_duplicates_with_declared_and_discovered_identities(self):
        for srcs in ([self.declared, self.blind()], [self.blind(), self.declared], [self.declared, self.declared]):
            with self.subTest(order=[s.expected_digest is not None for s in srcs]):
                if os.path.exists(self.s.objects.path(self.d)):
                    self.damage(self.d, 'missing')
                self.limits()
                self.failing(srcs, 'catalog.before')
                self.assertIsNone(self.s.objects.verify(self.d, SIZE))
                self.assert_ledger_equals_disk_unreconciled()
                self.assert_ceiling_enforced_afterwards()
                self.assert_reconciles()

    def test_duplicate_novel_content_then_failure_is_cleaned_up_once(self):
        novel = [self.r.source(13, 'n1.wav', n=64 * 1024), self.r.source(13, 'n2.wav', n=64 * 1024)]
        self.failing(novel, 'catalog.before', category='created')
        self.assertFalse(os.path.exists(self.s.objects.path(sha(audio(13, 64 * 1024)))))   # new and unreferenced: removed
        self.assert_ledger_equals_disk_unreconciled()
        self.assert_reconciles()
        self.assert_still_usable()

    def test_duplicate_novel_content_failing_at_its_own_publication(self):
        novel = [self.r.source(13, 'n1.wav', n=64 * 1024), self.r.source(13, 'n2.wav', n=64 * 1024)]
        self.failing(novel, 'object.renamed', category='created')             # on disk when the failure surfaced
        self.assertFalse(os.path.exists(self.s.objects.path(sha(audio(13, 64 * 1024)))))
        self.assert_ledger_equals_disk_unreconciled()
        self.assert_reconciles()

    def test_a_successful_transaction_with_duplicate_content_counts_it_once(self):
        gen = self.s.catalog.generation
        self.s.commit_library(sources=[self.blind('one.wav'), self.blind('two.wav')], category='published')
        self.assertEqual(self.s.catalog.generation, gen + 1)
        self.assertIsNone(self.s.objects.verify(self.d, SIZE))
        self.assert_settled()
        self.assert_ledger_equals_disk_unreconciled()
        before = self.led.usage()['created']
        self.assert_reconciles()
        self.assertEqual(self.led.usage()['created'], before)                  # not 2 x 2 MiB, not 0


    def test_one_failed_settlement_does_not_abandon_the_others_or_mask_the_error(self):
        real = self.shared.ledger.release
        n = []

        def release(token, *a, **k):
            n.append(token)
            if len(n) == 1:
                raise RuntimeError('settlement failed')
            return real(token, *a, **k)
        self.hook.arm('catalog.before')
        with mock.patch.object(self.shared.ledger, 'release', release):
            with self.assertRaises(StoreError) as cm:
                self.s.commit_library(sources=[self.blind()], category='published')
        self.assertEqual(cm.exception.code, E.IO_FAILED)                      # the ORIGINAL error
        self.assert_settled()
        self.assertIn(E.ACCOUNTING_UNRESOLVED, {p.code for p in self.s._problems})     # visible, not silent
        self.assert_reconciles()                       # a reading and a scan resolve it; nothing else does
        self.s.commit_library(sources=[self.r.source(3, 'later.wav', n=4096)])
        self.assertNotIn(E.ACCOUNTING_UNRESOLVED, {p.code for p in self.s._problems})  # and the next operation clears it

    def test_every_settlement_raising_still_attempts_every_reservation_and_keeps_the_original_error(self):
        calls = []

        def release(token, *a, **k):
            calls.append((token, k.get('remaining', 0) is None))
            raise RuntimeError('settlement failed')
        self.hook.arm('catalog.before')
        with mock.patch.object(self.shared.ledger, 'release', release):
            with self.assertRaises(StoreError) as cm:
                self.s.commit_library(sources=[self.blind()], category='published')
        self.assertEqual(cm.exception.code, E.IO_FAILED)
        tokens = {t for t, _ in calls}
        self.assertEqual(len(tokens), 2)                                      # both reservations were handled
        for t in tokens:                                                      # each fell back to the conservative form
            self.assertIn((t, True), calls)

    def test_the_residue_list_shorter_than_the_reservations_is_conservative_not_an_error(self):
        from cue.store.shared import Admission
        adm = Admission(self.shared, [Request('created', 4096, 8192, 'temporary')] * 3)
        with adm:
            self.assertEqual(len(adm.tokens), 3)
            self.assertFalse(adm.fail([{}]))                                  # entries 2 and 3 are unknown: whole footprint
        self.assertEqual(self.led.pending()[0], 0)
        self.assertTrue(self.led.unresolved())                                # visible until a scan reconciles it
        self.shared.collect()
        self.assertFalse(self.led.unresolved())

    def test_consecutive_failures_in_one_running_store_accumulate_nothing(self):
        for boundary in ('object.publish', 'object.renamed', 'catalog.before', 'object.publish', 'catalog.before'):
            if os.path.exists(self.s.objects.path(self.d)):
                self.damage(self.d, 'missing')                               # each round repairs a missing retained object
            self.failing([self.blind()], boundary)
            self.assert_reconciles()
            self.assertEqual(self.led.usage(), self.s.usage_by_category())
        self.assert_still_usable()

    def test_the_same_multi_category_paths_succeed_and_settle_everything(self):
        self.s.commit_library(sources=[self.blind()], category='published')
        self.assertIsNone(self.s.objects.verify(self.d, SIZE))
        self.assert_settled()
        self.assert_reconciles()
        self.damage(self.d, 'missing')
        self.s.commit_library(sources=[self.declared], category='published')
        self.assert_reconciles()

    def test_after_a_failure_the_same_submission_succeeds(self):
        self.failing([self.blind()], 'catalog.before')
        self.s.commit_library(sources=[self.blind()], category='published')
        self.assert_reconciles()
        self.assertIsNone(self.s.objects.verify(self.d, SIZE))


# -- F06d ---------------------------------------------------------------------------------------------------------------
class ObjectLayerObservationTests(_final.ObservationTests):
    """The object layer verifies an existing object before it reuses or replaces it. Whatever it finds is an observation
    of the store: dependent preparation is withdrawn BEFORE the replacement is attempted, so a failed repair cannot leave
    known-bad content playable."""

    for _n in [n for n in vars(_final.ObservationTests) if n.startswith('test_')]:
        locals()[_n] = None                                               # the inherited scenarios are not re-collected

    def setUp(self):
        super().setUp()
        self.hook = Hook()
        self.r.store.fault = self.hook
        self.r.store.objects.fault = self.hook

    del _n

    def blind(self, seed=1, name='again.wav'):
        return self.r.source(seed, name)                                  # no expected digest: identity is discovered

    def submit(self, boundary=None, seed=1, expect=E.IO_FAILED):
        st = self.r.store
        if boundary:
            self.hook.arm(boundary)
        try:
            if expect is None:
                return st.commit_library(sources=[self.blind(seed)])
            with self.assertRaises(StoreError) as cm:
                st.commit_library(sources=[self.blind(seed)])
            self.assertEqual(cm.exception.code, expect)
        finally:
            self.hook.disarm()

    def test_the_reviewed_scenario_same_size_corruption_found_at_publication_with_a_failing_repair(self):
        flip(self.obj(1))
        self.submit('object.publish')
        self.assertEqual(self.hook.fired, 1)
        self.assertNotEqual(sha(rd(self.obj(1))), sha(audio(1)))           # the old object is still corrupt
        self.assert_invalid(self.b1, self.b2)                              # ... and no longer playable, by name or active
        self.assert_still_ready(self.b3)

    def test_missing_retained_content_found_at_publication(self):
        os.chmod(self.obj(1), 0o600)
        os.unlink(self.obj(1))
        self.submit('object.publish')
        self.assert_invalid(self.b1, self.b2)
        self.assert_still_ready(self.b3)

    def test_truncated_retained_content_found_at_publication(self):
        os.chmod(self.obj(1), 0o600)
        with open(self.obj(1), 'r+b') as f:
            f.truncate(100)
        self.submit('object.publish')
        self.assert_invalid(self.b1, self.b2)

    def test_unreadable_retained_content_is_unverified_not_damaged(self):
        from cue.store import fsio
        real = fsio.sha256_path
        target = self.obj(1)

        def sha256_path(p, *a, **k):
            if p == target:
                raise PermissionError(13, 'denied')
            return real(p, *a, **k)
        with mock.patch.object(fsio, 'sha256_path', sha256_path):
            self.submit('object.publish')
        self.assert_invalid(self.b1, self.b2, state='unverified')
        self.assertIn('VERIFICATION_UNAVAILABLE', row(self.r.store, self.b1)['not_ready_because'])
        self.assert_still_ready(self.b3)

    def test_successful_replacement_does_not_restore_preparation_only_a_fresh_prepare_does(self):
        st = self.r.store
        flip(self.obj(1))
        self.submit(expect=None)
        self.assertEqual(sha(rd(self.obj(1))), sha(audio(1)))              # repaired
        self.assert_invalid(self.b1, self.b2)                              # still not playable
        st.prepare(self.b1)
        st.prepare(self.b2)
        self.assert_still_ready(self.b1, self.b2, self.b3)

    def test_failure_after_replacement_but_before_catalog_commit(self):
        flip(self.obj(1))
        gen = self.r.store.catalog.generation
        self.submit('catalog.before')
        self.assertEqual(self.r.store.catalog.generation, gen)
        self.assertEqual(sha(rd(self.obj(1))), sha(audio(1)))              # the repair landed
        self.assert_invalid(self.b1, self.b2)                              # but nothing was re-prepared
        self.assert_still_ready(self.b3)

    def test_a_shared_object_invalidates_every_dependent_build_and_only_those(self):
        flip(self.obj(2))                                                  # shared by b1 and b2 (a renamed song)
        self.submit('object.publish', seed=2)
        self.assert_invalid(self.b1, self.b2)
        self.assert_still_ready(self.b3)

    def test_an_intact_duplicate_does_not_invalidate_anything(self):
        self.submit(expect=None)
        self.assert_still_ready(self.b1, self.b2, self.b3)

    def test_snapshot_and_plan_agree_after_a_failed_repair(self):
        flip(self.obj(1))
        self.submit('object.publish')
        for b in (self.b1, self.b2, self.b3):
            ready = row(self.r.store, b)['playback_ready']
            try:
                plan = self.r.store.playback_plan(b)
            except StoreError:
                plan = None
            self.assertEqual(ready, plan is not None)

    # -- F06e: an unexpected entry where a retained object belongs is an observation too ------------------------------
    def occupy(self, how):
        path = self.obj(1)
        os.chmod(path, 0o600)
        os.unlink(path)
        if how == 'directory':
            os.mkdir(path)
        else:
            self.target = os.path.join(self.r.tmp, 'elsewhere')
            with open(self.target, 'wb') as f:
                f.write(b'not audio')
            os.symlink(self.target, path)
        return path

    def test_an_unexpected_entry_in_place_of_a_retained_object_withdraws_preparation(self):
        for how in ('directory', 'symlink'):
            with self.subTest(how):
                self.tearDown_rig()
                path = self.occupy(how)
                with self.assertRaises(StoreError) as cm:
                    self.r.store.commit_library(sources=[self.blind()])
                self.assertEqual(cm.exception.code, E.UNSAFE_PATH)             # the refusal is preserved
                if how == 'directory':
                    self.assertTrue(os.path.isdir(path) and not os.path.islink(path) and os.listdir(path) == [])
                else:
                    self.assertTrue(os.path.islink(path) and os.readlink(path) == self.target)
                    with open(self.target, 'rb') as f:
                        self.assertEqual(f.read(), b'not audio')             # never followed or replaced
                self.assert_invalid(self.b1, self.b2)                           # every dependent build, plan and snapshot
                e = self.refused(self.r.store, 'damaged', self.b1)
                self.assertIn(E.UNSAFE_LAYOUT, e.detail['reasons'])
                self.assert_still_ready(self.b3)                               # the unrelated build
                with mock.patch('os.stat', side_effect=AssertionError), mock.patch('os.lstat', side_effect=AssertionError), \
                        mock.patch('builtins.open', side_effect=AssertionError), \
                        mock.patch('os.listdir', side_effect=AssertionError):
                    self.assert_still_ready_memory()

    def tearDown_rig(self):
        """Fresh rig per sub-case (setUp's prepared builds), with the hooked store."""
        self.r.cleanup()
        self.setUp()

    def test_no_second_observation_mechanism_in_the_object_layer(self):
        import inspect
        from cue.store import objects
        self.assertNotIn('_bad_digests', inspect.getsource(objects))
        self.assertIn('check', inspect.signature(objects.ObjectStore.publish).parameters)


if __name__ == '__main__':
    unittest.main()
