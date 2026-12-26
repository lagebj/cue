"""Regression tests for the third independent review of PR 25 (F13, F14). SIMULATED: fake filesystem adapters,
controlled barriers with bounded waits; nothing here is hardware evidence."""
import threading
import unittest

from cue.controller.config_service import ConfigFs, ConfigService
from cue.modes import Mode
from tests.controllerrig import SimulatedController, make_core, temp_config
from tests.test_controller_remediation import FaultFs, finish, run, WAIT

P, M = Mode.PERFORMANCE, Mode.MANAGEMENT


class ProbeFs(FaultFs):
    """Records, for every adapter method, whether the appliance arbitration lock was held during the call."""
    app = None

    def __init__(self, fail=None):
        super().__init__(fail)
        self.held = []

    def _probe(self, op):
        if self.app is not None:
            self.held.append((op, self.app._lock._is_owned()))

    def read(self, path):
        self._probe('read')
        return super().read(path)

    def exists(self, path):
        self._probe('exists')
        return super().exists(path)

    def write_temp(self, path, data):
        self._probe('write_temp')
        return super().write_temp(path, data)

    def replace(self, tmp, path):
        self._probe('replace')
        return super().replace(tmp, path)

    def remove(self, tmp):
        self._probe('remove')
        return super().remove(tmp)


class Fixture(unittest.TestCase):
    FAIL = None

    def setUp(self):
        self.path, _ = temp_config(self)
        self.fs = ProbeFs(self.FAIL)
        self.svc = ConfigService(self.path, fs=self.fs)
        self.core, self.app, _ = make_core(modes=(P, M), config=self.svc)
        self.fs.app = self.app
        self.c = self.session()
        r = self.c.send('config.stage', {'changes': {'logging.level': 'DEBUG'}}, expect={'config': self.svc.revision()})
        self.assertEqual(r.outcome, 'accepted')
        self.payload = {'proposal_id': r.result['proposal']}
        self.token = self.c.send('config.apply', self.payload, expect={'config': self.svc.revision()}
                                 ).result['confirmation_token']
        self.before = self.text()
        self.fs.calls.clear()

    def session(self, label='sim-zenpad'):
        c = SimulatedController(self.core, label)
        c.connect()
        self.assertEqual(c.confirm('mode.request', {'target': 'management'}).outcome in ('accepted', 'rejected'), True)
        c.refresh()
        return c

    def confirmed(self):
        return self.c.send('config.apply', self.payload, expect={'config': self.svc.revision()},
                           confirmation=self.token)

    def text(self):
        with open(self.path, encoding='utf-8') as f:
            return f.read()

    def pause_before_execution(self):
        reached, release = threading.Event(), threading.Event()
        orig = self.svc.execute_apply

        def wrapped(*a, **k):
            reached.set()
            release.wait(WAIT)
            return orig(*a, **k)
        self.svc.execute_apply = wrapped
        return reached, release

    def assertReleased(self):
        self.assertEqual(self.app.transactions_active, 0)
        self.assertIsNone(self.svc._applying)

    def disconnected_apply(self):
        """Admit the apply, disconnect its owner before execution, let it run; return the response."""
        reached, release = self.pause_before_execution()
        t, box = run(self.confirmed)
        self.assertTrue(reached.wait(WAIT))
        self.assertEqual(self.app.transactions_active, 1)
        self.c.disconnect()
        release.set()
        return finish(self, t, box)

    def fresh_session_can_manage(self):
        c2 = self.session('sim-terminal')
        r = c2.send('config.stage', {'changes': {'logging.level': 'ERROR'}}, expect={'config': self.svc.revision()})
        self.assertEqual((r.outcome, r.reason), ('accepted', None))
        self.assertEqual(c2.send('config.discard').outcome, 'accepted')


class OrphanedProposalTests(Fixture):                      # F13
    def test_disconnect_after_admission_then_success_applies_and_leaves_nothing(self):
        r = self.disconnected_apply()
        self.assertEqual(r.outcome, 'accepted')
        self.assertIn('DEBUG', self.text())
        self.assertIsNone(self.svc.staged_status())
        self.assertReleased()

    def test_a_disconnected_owner_leaves_no_proposal_after_an_unchanged_verified_failure(self):
        self.fs.fail = {('write_temp', 1): 'before'}
        r = self.disconnected_apply()
        self.assertEqual(r.reason, 'CONFIG_APPLY_FAILED')
        self.assertEqual(self.text(), self.before)
        self.assertFalse(self.svc.recovery_required)
        self.assertIsNone(self.svc.staged_status())            # nothing orphaned under a closed session
        self.assertReleased()
        self.fresh_session_can_manage()

    def test_a_disconnected_owner_leaves_no_proposal_after_a_verified_restoration(self):
        self.fs.fail = {('replace', 2): 'before'}              # the live replacement fails after the rollback copy
        r = self.disconnected_apply()
        self.assertEqual(r.reason, 'CONFIG_APPLY_FAILED')
        self.assertEqual(self.text(), self.before)
        self.assertFalse(self.svc.recovery_required)
        self.assertIsNone(self.svc.staged_status())
        self.assertReleased()
        self.fresh_session_can_manage()

    def test_no_proposal_is_transferred_or_retried_on_reconnection(self):
        self.fs.fail = {('write_temp', 1): 'before'}
        self.disconnected_apply()
        c2 = self.session('sim-terminal')
        self.assertEqual(c2.send('config.apply', self.payload, expect={'config': self.svc.revision()}
                                 ).reason, 'NO_STAGED_CHANGE')
        self.assertEqual(self.text(), self.before)

    def test_a_connected_owner_keeps_its_failed_proposal_and_can_discard_it(self):
        self.fs.fail = {('write_temp', 1): 'before'}
        r = self.confirmed()
        self.assertEqual(r.reason, 'CONFIG_APPLY_FAILED')
        self.assertIsNotNone(self.svc.staged_status(self.c.epoch, self.c.session))
        self.assertReleased()
        self.assertEqual(self.c.send('config.discard').outcome, 'accepted')

    def test_an_unexpected_exception_releases_the_reservation_and_the_pin(self):
        orig = self.svc._apply_locked

        def boom(*a, **k):
            raise RuntimeError('unexpected')
        self.svc._apply_locked = boom
        try:
            self.confirmed()
        except RuntimeError:
            pass
        self.svc._apply_locked = orig
        self.assertReleased()
        self.assertEqual(self.text(), self.before)

    def test_an_unexpected_exception_after_the_owner_left_also_leaves_nothing(self):
        self.svc._apply_locked = lambda *a, **k: (_ for _ in ()).throw(RuntimeError('unexpected'))
        reached, release = self.pause_before_execution()
        t, box = run(lambda: self._swallow(self.confirmed))
        self.assertTrue(reached.wait(WAIT))
        self.c.disconnect()
        release.set()
        t.join(WAIT)
        self.assertFalse(t.is_alive())
        self.assertReleased()
        self.assertIsNone(self.svc.staged_status())
        self.fresh_session_can_manage()

    @staticmethod
    def _swallow(fn):
        try:
            return fn()
        except RuntimeError:
            return None

    def test_recovery_required_stays_fail_closed(self):
        self.fs.fail = {('replace', 2): 'before', ('replace', 3): 'before', ('replace', 4): 'before'}
        r = self.disconnected_apply()
        self.assertIn(r.reason, ('CONFIG_RECOVERY_REQUIRED', 'CONFIG_APPLY_FAILED'))
        if self.svc.recovery_required:
            c2 = self.session('sim-terminal')
            self.assertEqual(c2.send('config.stage', {'changes': {'logging.level': 'ERROR'}},
                                     expect={'config': self.svc.revision()}).reason, 'CONFIG_RECOVERY_REQUIRED')
            self.fs.fail = {}
            self.svc.reconcile()
            self.assertFalse(self.svc.recovery_required)
        self.assertReleased()


class AdmissionIoBoundaryTests(Fixture):                   # F14
    def assertNoIoUnderLock(self):
        self.assertTrue(self.fs.held, 'the probe saw no filesystem call')
        self.assertEqual([h for h in self.fs.held if h[1]], [], 'filesystem I/O ran under the arbitration lock')

    def interfere_after_prereads(self, action):
        """Run `action` after the out-of-lock pre-reads and before the definitive admission step."""
        orig = self.svc.staged_digest

        def hooked(*a, **k):
            out = orig(*a, **k)
            self.svc.staged_digest = orig
            action()
            return out
        self.svc.staged_digest = hooked

    def test_successful_admission_and_application_do_no_io_under_the_lock(self):
        self.assertEqual(self.confirmed().outcome, 'accepted')
        self.assertNoIoUnderLock()
        self.assertReleased()

    def test_a_discarded_proposal_is_refused_without_io_under_the_lock(self):
        self.interfere_after_prereads(lambda: self.svc.discard())
        r = self.confirmed()
        self.assertEqual(r.reason, 'NO_STAGED_CHANGE')           # the precise path the reviewer identified
        self.assertIsNotNone(r.config_revision)                  # the revision is still reported, read outside the lock
        self.assertNoIoUnderLock()
        self.assertReleased()
        self.assertEqual(self.text(), self.before)

    def test_changed_ownership_is_refused_without_io_under_the_lock(self):
        def swap():
            self.svc.discard()
            self.svc.stage('someone-else', self.app.control_epoch, self.svc.revision(), {'logging.level': 'ERROR'})
        self.interfere_after_prereads(swap)
        r = self.confirmed()
        self.assertEqual(r.reason, 'NO_STAGED_CHANGE')
        self.assertNoIoUnderLock()
        self.assertReleased()
        self.assertEqual(self.text(), self.before)

    def test_recovery_required_is_refused_without_io_under_the_lock(self):
        self.interfere_after_prereads(lambda: setattr(self.svc, '_recovery', 'injected'))
        r = self.confirmed()
        self.assertEqual(r.reason, 'CONFIG_RECOVERY_REQUIRED')
        self.assertNoIoUnderLock()
        self.assertReleased()
        self.assertEqual(self.text(), self.before)

    def test_an_exception_during_proposal_admission_strands_nothing(self):
        def boom(*a, **k):
            raise RuntimeError('admission failure')
        self.svc.begin_apply = boom
        try:
            self.confirmed()
        except RuntimeError:
            pass
        self.assertReleased()
        self.assertEqual(self.text(), self.before)
        del self.svc.begin_apply
        self.assertEqual(self.c.send('config.discard').outcome, 'accepted')

    def test_other_configuration_refusals_read_the_revision_outside_the_lock_too(self):
        self.fs.held.clear()
        self.assertEqual(self.c.send('config.apply', {'proposal_id': 'nope'}, expect={'config': self.svc.revision()}
                                     ).reason, 'NO_STAGED_CHANGE')
        self.assertEqual(self.c.send('config.rollback', expect={'config': self.svc.revision()}).reason,
                         'NO_PREVIOUS_CONFIGURATION')
        self.assertEqual(self.c.send('config.apply', self.payload, expect={'config': 'f' * 16}).reason,
                         'REVISION_CONFLICT')
        self.assertEqual(self.c.send('config.discard').outcome, 'accepted')
        self.assertEqual(self.c.send('config.discard').reason, 'NO_STAGED_CHANGE')
        self.assertNoIoUnderLock()
        self.assertReleased()


if __name__ == '__main__':
    unittest.main()
