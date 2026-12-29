"""PR 40 final integrity remediation, F18: a filesystem INSPECTION failure is never physical reclamation. Present / absent / unknown are distinct; only a
positively established absence counts. Real controller, asynchronous storage job, real store and object files; the failures are injected at the real
`lstat`/`unlink`. No hardware."""
import errno
import os
import unittest
from unittest import mock

from cue.store import fsio
from tests.test_storage_timing_removal_accounting import Base


def failing_lstat(targets, err=errno.EIO, after=0):
    """`os.lstat` raising `err` for the object paths in `targets`, after `after` successful inspections of them."""
    real, seen = os.lstat, {'n': 0}

    def lstat(path, *a, **k):
        if str(path) in targets:
            seen['n'] += 1
            if seen['n'] > after:
                raise OSError(err, os.strerror(err))
        return real(path, *a, **k)
    return mock.patch('cue.store.fsio.os.lstat', lstat)


def failing_inspect(targets, err=errno.EIO, after=0):
    """The ACCOUNTING's own inspection (`fsio.inspect_file`) fails for the object paths in `targets` after `after` successful looks: the collector and
    the store keep working, exactly as when only the final accounting cannot read a document's state."""
    real, seen = fsio.inspect_file, {'n': 0}

    def inspect(path, parent=None):
        if str(path) in targets:
            seen['n'] += 1
            if seen['n'] > after:
                return fsio.UNKNOWN, 0, errno.errorcode[err]
        return real(path, parent)
    return mock.patch('cue.backup.service.fsio.inspect_file', inspect)


class Inspection(Base):
    def p(self, s):
        return self.path(self.obs(s))

    def final_failure(self, err, songs=('alpha',)):
        """The reviewer's scenario: a persistent unlink failure, then the final accounting cannot inspect the document."""
        d = self.obs('alpha')
        self.digest = d
        with self.failing_unlink({d}), failing_inspect({self.path(d)}, err, after=2):    # the baseline and the in-step observation succeed
            return self.run_it(songs=list(songs))

    def assert_unverified(self, res, bytes_=0):
        self.assertEqual(res['metadata'], 'committed')
        self.assertEqual(res['selection']['reclaimed_bytes'], bytes_)
        self.assertEqual(res['selection']['documents_unverified'], 1)
        self.assertEqual(res['physical'], 'unverified')
        self.assertNotEqual(res['physical'], 'complete')
        self.assertEqual(res['cleanup'], {'failed': True, 'reason': 'PHYSICAL_STATE_UNVERIFIED'})
        self.assertEqual(res['diagnostics']['attribution'], 'uncertain')

    def test_1_2_3_a_persistent_unlink_failure_then_an_inspection_error_is_never_complete(self):
        for err in (errno.EIO, errno.EACCES, errno.ESTALE, errno.EPERM):
            with self.subTest(err=errno.errorcode[err]):
                self.tearDown_()
                self.setUp()
                res = self.final_failure(err, songs=('alpha',))
                self.assertTrue(self.on_disk(self.digest))                                       # it IS still there
                self.assert_unverified(res)

    def tearDown_(self):
        self.w.close()

    def test_4_an_inspection_failure_while_establishing_the_baseline_invents_no_size(self):
        d = self.obs('alpha')
        with failing_lstat({self.path(d)}, errno.EIO, after=0):
            res = self.run_it(songs=['alpha'])
        self.assertEqual(res['metadata'], 'committed')
        self.assertEqual(res['selection']['reclaimed_bytes'], 0)                              # no number is manufactured
        self.assertEqual(res['selection']['documents_unverified'], 1)
        self.assertEqual(res['physical'], 'unverified')

    def test_4b_unknown_before_but_confirmed_absent_afterwards_is_complete_with_an_unclaimed_size(self):
        d = self.obs('alpha')
        with failing_lstat({self.path(d)}, errno.EIO, after=0) as m:
            pass
        real, n = os.lstat, {'n': 0}

        def lstat(path, *a, **k):
            if str(path) == self.path(d):
                n['n'] += 1
                if n['n'] == 1:                                                             # ONLY the baseline inspection fails
                    raise OSError(errno.EIO, 'io')
            return real(path, *a, **k)
        with mock.patch('cue.store.fsio.os.lstat', lstat):
            res = self.run_it(songs=['alpha'])
        self.assertFalse(self.on_disk(d))
        self.assertEqual((res['physical'], res['selection']['documents_removed'], res['selection']['reclaimed_bytes']), ('complete', 0, 0))
        self.assertEqual(res['diagnostics']['documents_removed_size_unknown'], 1)
        self.assertEqual(res['diagnostics']['attribution'], 'uncertain')                     # confirmed gone, but how large it was is not known

    def test_5_an_inspection_failure_during_an_intermediate_step_is_a_diagnostic_only(self):
        a = self.obs('alpha')
        before = self.allocated(a, self.obs('beta'))
        real, n = fsio.inspect_file, {'n': 0}

        def inspect(path, parent=None):
            if str(path) == self.path(a):
                n['n'] += 1
                if n['n'] == 2:                                                             # the observation right after step 1
                    return fsio.UNKNOWN, 0, 'EIO'
            return real(path, parent)
        with mock.patch('cue.backup.service.fsio.inspect_file', inspect):
            res = self.run_it()
        self.assertEqual((res['physical'], res['selection']['reclaimed_bytes']), ('complete', before))     # the FINAL state decides
        self.assertGreaterEqual(res['diagnostics']['cleanup_failures_during_execution'], 1)

    def test_6_an_inspection_exception_after_the_commit_never_hides_the_committed_removal(self):
        real, n = fsio.inspect_file, {'n': 0}

        def inspect(path, parent=None):
            n['n'] += 1
            if n['n'] > 2:                                                                  # the baseline of both documents succeeded
                raise RuntimeError('boom')
            return real(path, parent)
        with mock.patch('cue.backup.service.fsio.inspect_file', inspect):
            res = self.run_it()
        self.assertEqual((res['outcome'], res['metadata'], len(res['removed'])), ('removed', 'committed', 2))
        self.assertNotEqual(res['physical'], 'complete')
        self.assertEqual(res['selection']['reclaimed_bytes'], 0)

    def test_7_and_8_confirmed_absence_and_confirmed_presence(self):
        a, b = self.obs('alpha'), self.obs('beta')
        want = self.allocated(b)
        with self.failing_unlink({a}):
            res = self.run_it()
        self.assertEqual((res['selection']['reclaimed_bytes'], res['selection']['documents_removed'], res['selection']['documents_awaiting_cleanup'],
                          res['selection']['documents_unverified']), (want, 1, 1, 0))
        self.assertEqual((res['physical'], res['cleanup']['reason']), ('pending', 'CLEANUP_FAILED'))

    def test_9_unknown_final_state_mixed_with_successfully_removed_documents(self):
        a, b = self.obs('alpha'), self.obs('beta')
        want_b = self.allocated(b)
        with self.failing_unlink({a}), failing_inspect({self.path(a)}, errno.EIO, after=2):
            res = self.run_it()
        self.assertEqual((res['selection']['reclaimed_bytes'], res['selection']['documents_removed'], res['selection']['documents_unverified']), (want_b, 1, 1))
        self.assertEqual(res['physical'], 'unverified')
        self.assertIsNone(res['unrelated_maintenance']['bytes'])                                # never relabelled as unrelated reclamation

    def test_11_unknown_state_during_a_partially_completed_batch(self):
        a = self.obs('alpha')
        with self.failing_unlink({a}), failing_inspect({self.path(a)}, errno.EIO, after=2):
            res = self.run_it(after_step=lambda: self.r.observe(9, song='beta'))
        self.assertEqual((res['outcome'], res['stopped_because'], res['metadata']), ('partly_removed', 'REVIEW_STALE', 'partly_committed'))
        self.assertEqual(len(res['removed']), 1)
        self.assertEqual(len(res['not_removed']), 1)
        self.assertEqual((res['physical'], res['selection']['documents_unverified']), ('unverified', 1))
        self.assertTrue(self.on_disk(self.obs('beta')))

    def test_14_unrelated_maintenance_is_not_invented_while_selected_accounting_is_uncertain(self):
        import hashlib
        junk = hashlib.sha256(b'abandoned').hexdigest()
        os.makedirs(os.path.dirname(self.path(junk)), exist_ok=True)
        open(self.path(junk), 'wb').write(b'x' * 9000)
        a = self.obs('alpha')
        with failing_lstat({self.path(a)}, errno.EIO, after=1):
            res = self.run_it(songs=['alpha'])
        self.assertEqual(res['diagnostics']['attribution'], 'uncertain')
        self.assertIsNone(res['unrelated_maintenance']['bytes'])
        self.assertIsNone(res['unrelated_maintenance']['objects'])

    def test_15_a_later_successful_recovery_settles_an_unknown_outcome(self):
        a = self.obs('alpha')
        with self.failing_unlink({a}), failing_inspect({self.path(a)}, errno.EIO, after=2):
            res = self.run_it(songs=['alpha'])
        self.assertEqual(res['physical'], 'unverified')
        self.assertTrue(self.on_disk(a))
        self.assertEqual(self.st.recover().objects_removed, 1)
        self.assertFalse(self.on_disk(a))

    def test_16_the_controller_presents_the_unresolved_physical_outcome(self):
        res = self.final_failure(errno.EIO)
        tx = self.w.c.send('inspect.transaction').result['transaction']
        self.assertEqual((tx['state'], tx['result']['physical'], tx['result']['metadata']), ('succeeded', 'unverified', 'committed'))
        self.assertEqual(tx['result']['cleanup']['reason'], 'PHYSICAL_STATE_UNVERIFIED')
        self.assertTrue(tx['result']['selection']['documents_unverified'])
        del res


class InspectFile(unittest.TestCase):
    """The primitive: one lstat, never following, never `exists`."""

    def setUp(self):
        import tempfile
        self.d = tempfile.mkdtemp()
        self.addCleanup(__import__('shutil').rmtree, self.d, True)

    def test_present_absent_and_the_unavailable_parent(self):
        f = os.path.join(self.d, 'x')
        open(f, 'wb').write(b'a' * 5000)
        st, size, _ = fsio.inspect_file(f)
        self.assertEqual((st, size % 512, size > 0), (fsio.PRESENT, 0, True))
        os.unlink(f)
        self.assertEqual(fsio.inspect_file(f)[0], fsio.ABSENT)
        self.assertEqual(fsio.inspect_file(os.path.join(self.d, 'gone', 'x'))[0], fsio.UNKNOWN)       # 12: an unavailable parent is not an absence

    def test_13_a_symlink_or_directory_is_unexpected_and_never_followed(self):
        target = os.path.join(self.d, 't')
        open(target, 'w').write('x')
        link = os.path.join(self.d, 'l')
        os.symlink(target, link)
        os.mkdir(os.path.join(self.d, 'dir'))
        self.assertEqual(fsio.inspect_file(link)[0], fsio.UNEXPECTED)
        self.assertEqual(fsio.inspect_file(os.path.join(self.d, 'dir'))[0], fsio.UNEXPECTED)
        os.unlink(target)
        self.assertEqual(fsio.inspect_file(link)[0], fsio.UNEXPECTED)                                  # a dangling link is still a link

    def test_each_error_is_unknown(self):
        f = os.path.join(self.d, 'x')
        for err in (errno.EIO, errno.EACCES, errno.EPERM, errno.ESTALE):
            with mock.patch('cue.store.fsio.os.lstat', side_effect=OSError(err, 'x')):
                st, _, why = fsio.inspect_file(f)
            self.assertEqual((st, why), (fsio.UNKNOWN, errno.errorcode[err]))


class ObjectStoreUnavailable(Base):
    def test_12_an_unavailable_object_store_directory_is_unverified_not_reclaimed(self):
        a, b = self.obs('alpha'), self.obs('beta')
        real = os.lstat
        objects_dir = self.st.objects.dir

        def lstat(path, *k, **kw):
            if str(path) in (objects_dir,) or str(path).startswith(objects_dir + os.sep):
                if getattr(lstat, 'down', False):
                    raise OSError(errno.EIO, 'volume')
            return real(path, *k, **kw)
        real_reset = self.st.reset

        def reset(*x, **y):
            out = real_reset(*x, **y)
            lstat.down = True                                                              # the volume goes away right after the first commit
            return out
        with mock.patch('cue.store.fsio.os.lstat', lstat), mock.patch.object(self.st, 'reset', reset):
            res = self.run_it()
        self.assertEqual(res['metadata'], 'committed')
        self.assertIn(res['physical'], ('unverified', 'pending'))
        self.assertNotEqual(res['physical'], 'complete')
        self.assertEqual(res['selection']['reclaimed_bytes'] % 1, 0)


if __name__ == '__main__':
    unittest.main()
