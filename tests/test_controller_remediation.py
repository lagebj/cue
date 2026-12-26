"""Regression tests for the independent review of PR 25 (findings F01 to F07). SIMULATED: fake adapters, fake
capabilities and controlled blocking filesystems; nothing here is a transport, a device or hardware evidence.

Every concurrency test uses events and barriers with bounded waits: correctness is never inferred from a sleep,
and a deadlock fails the test instead of hanging it.
"""
import os
import threading
import unittest

from cue.controller.config_service import ConfigFs, ConfigService, revision_of
from cue.controller.link import SnapshotLink
from cue.controller.sessions import Refusal
from cue.modes import Mode
from tests.controllerrig import (SimulatedController, SimulatedCreative, authorizer, enter, make_core, temp_config)

WAIT = 5.0
P, C, M = Mode.PERFORMANCE, Mode.CREATIVE, Mode.MANAGEMENT


def run(fn, *a):
    """Run fn in a thread; returns (thread, box). box[0] holds the result once finished."""
    box = []
    t = threading.Thread(target=lambda: box.append(fn(*a)), daemon=True)
    t.start()
    return t, box


def finish(testcase, t, box):
    t.join(WAIT)
    testcase.assertFalse(t.is_alive(), 'deadlock: the thread did not finish')
    return box[0]


class PauseAfterReservation:
    """Pauses the NEXT request that was successfully reserved, between reservation and admission."""

    def __init__(self, core):
        self.reached, self.release, self.armed = threading.Event(), threading.Event(), True
        orig = core.sessions.reserve

        def reserve(*a, **k):
            r = orig(*a, **k)
            if self.armed and not isinstance(r, Refusal):
                self.armed = False
                self.reached.set()
                self.release.wait(WAIT)
            return r
        core.sessions.reserve = reserve


def recorder(app):
    seen = []
    orig = app.execute

    def execute(command, epoch=None):
        seen.append(command)
        return orig(command, epoch)
    app.execute = execute
    return seen


class SessionAdmissionTests(unittest.TestCase):           # F01
    def setUp(self):
        self.core, self.app, self.player = make_core(modes=(P, M))
        self.c = SimulatedController(self.core)
        self.c.connect()

    def test_a_request_whose_session_disconnected_before_admission_never_executes(self):
        pause = PauseAfterReservation(self.core)
        t, box = run(self.c.send, 'cue.next')
        self.assertTrue(pause.reached.wait(WAIT))
        self.c.disconnect()
        pause.release.set()
        r = finish(self, t, box)
        self.assertEqual((r.outcome, r.reason), ('rejected', 'SESSION_INVALID'))
        self.assertEqual(self.app.snapshot().position, 1)

    def test_a_request_waiting_for_admission_does_not_survive_a_reconnect(self):
        pause = PauseAfterReservation(self.core)
        t, box = run(self.c.send, 'cue.next')
        self.assertTrue(pause.reached.wait(WAIT))
        self.c.disconnect()
        c2 = SimulatedController(self.core)
        c2.connect()
        pause.release.set()
        self.assertEqual(finish(self, t, box).reason, 'SESSION_INVALID')
        self.assertEqual(self.app.snapshot().position, 1)
        self.assertNotEqual(c2.session, self.c.session)

    def test_a_superseded_request_is_refused_and_effects_never_run_in_reverse_order(self):
        seen = recorder(self.app)
        self.app.execute('next')           # position 2, so RESET is observable
        seen.clear()
        pause = PauseAfterReservation(self.core)
        t, box = run(self.c.send, 'cue.next')        # seq 1, delayed after reservation
        self.assertTrue(pause.reached.wait(WAIT))
        r2 = self.c.send('cue.reset')                # seq 2 executes first
        self.assertEqual(r2.outcome, 'accepted')
        pause.release.set()
        r1 = finish(self, t, box)
        self.assertEqual((r1.outcome, r1.reason), ('rejected', 'OUT_OF_ORDER_REQUEST'))
        self.assertEqual(seen, ['reset'])
        self.assertEqual(self.app.snapshot().position, 1)

    def test_a_stale_control_epoch_after_reservation_is_refused(self):
        pause = PauseAfterReservation(self.core)
        t, box = run(self.c.send, 'cue.next')
        self.assertTrue(pause.reached.wait(WAIT))
        c2 = SimulatedController(self.core, 'sim-terminal')
        c2.connect()
        self.assertEqual(c2.confirm('mode.request', {'target': 'management'}).outcome, 'accepted')
        pause.release.set()
        self.assertEqual(finish(self, t, box).reason, 'STALE_EPOCH')
        self.assertEqual(self.app.snapshot().position, 1)

    def test_a_replay_while_the_first_execution_is_pending_is_a_duplicate_and_does_not_execute_twice(self):
        seen = recorder(self.app)
        pause = PauseAfterReservation(self.core)
        m = self.c.message('cue.next')
        t, box = run(self.core.submit, m)
        self.assertTrue(pause.reached.wait(WAIT))
        self.assertEqual(self.core.submit(m).reason, 'DUPLICATE_REQUEST')
        pause.release.set()
        self.assertEqual(finish(self, t, box).outcome, 'accepted')
        self.assertEqual(seen, ['next'])

    def test_a_replay_after_history_eviction_is_still_refused_by_its_sequence(self):
        first = self.c.message('inspect.status')
        self.assertEqual(self.core.submit(first).outcome, 'accepted')
        for _ in range(70):
            self.c.send('inspect.status')
        self.assertEqual(self.core.submit(first).reason, 'OUT_OF_ORDER_REQUEST')

    def test_refused_requests_leave_the_authoritative_state_unchanged(self):
        before = (self.app.snapshot(), self.app.mode, self.app.control_epoch)
        for m in (self.c.message('cue.next', epoch=99), self.c.message('cue.go'), self.c.message('layer.lock',
                  {'layer_id': 'x'}, expect={'domain': 1})):
            self.assertEqual(self.core.submit(m).outcome in ('rejected', 'unavailable'), True)
        self.assertEqual(before, (self.app.snapshot(), self.app.mode, self.app.control_epoch))

    def test_session_churn_leaves_nothing_behind_and_identities_are_never_reused(self):
        seen = set()
        for _ in range(300):
            c = SimulatedController(self.core, 'sim-terminal')
            c.connect()
            self.assertNotIn(c.session, seen)
            seen.add(c.session)
            c.send('inspect.status')
            c.disconnect()
        self.assertEqual(len(self.core.sessions), 1)

    def test_physical_go_and_stop_need_no_session_at_all(self):
        self.c.disconnect()
        self.assertTrue(self.app.execute('go').accepted)
        self.assertTrue(self.app.execute('stop').accepted)


class AdmittedOperationTests(unittest.TestCase):          # F01 and F06
    def setUp(self):
        self.cr = SimulatedCreative()
        self.core, self.app, _ = make_core(modes=(P, C), creative=self.cr)
        self.cr.app = self.app
        self.c = SimulatedController(self.core)
        self.c.connect()
        self.c.confirm('mode.request', {'target': 'creative'})
        self.c.refresh()

    def test_an_operation_admitted_before_the_disconnect_keeps_its_own_lifecycle(self):
        self.cr.hold = threading.Event()
        t, box = run(self.c.send, 'draft.create', {'name': 'Riff'})
        self.assertTrue(self.cr.entered.wait(WAIT))
        self.c.disconnect()
        self.cr.hold.set()
        r = finish(self, t, box)
        self.assertEqual(r.outcome, 'accepted')
        self.assertEqual([c[0] for c in self.cr.calls], ['draft.create'])


class StalledProviderTests(unittest.TestCase):            # F06
    def setUp(self):
        self.cr = SimulatedCreative()
        self.core, self.app, self.player = make_core(modes=(P, C), creative=self.cr)
        self.cr.app = self.app
        self.c = SimulatedController(self.core)
        self.c.connect()

    def stalled_inspection(self):
        self.cr.hold = threading.Event()
        t, box = run(self.c.send, 'inspect.library')
        self.assertTrue(self.cr.entered.wait(WAIT), 'the inspection never reached the provider')
        return t, box

    def test_physical_go_proceeds_while_a_read_only_inspection_is_stalled(self):
        t, box = self.stalled_inspection()
        try:
            g, gbox = run(self.app.execute, 'go')
            g.join(2.0)
            self.assertFalse(g.is_alive(), 'physical GO was blocked by a stalled capability provider')
            self.assertTrue(gbox[0].accepted)
            self.assertEqual(len(self.player.plays), 1)
        finally:
            self.cr.hold.set()
        finish(self, t, box)

    def test_physical_stop_proceeds_while_a_read_only_inspection_is_stalled(self):
        self.assertTrue(self.app.execute('go').accepted)
        t, box = self.stalled_inspection()
        try:
            s, sbox = run(self.app.execute, 'stop')
            s.join(2.0)
            self.assertFalse(s.is_alive(), 'physical STOP was blocked by a stalled capability provider')
            self.assertTrue(sbox[0].accepted)
        finally:
            self.cr.hold.set()
        finish(self, t, box)

    def test_a_provider_result_arriving_after_the_epoch_changed_is_never_committed(self):
        self.c.confirm('mode.request', {'target': 'creative'})
        self.c.refresh()
        self.cr.hold = threading.Event()
        t, box = run(self.c.send, 'draft.create', {'name': 'Late'})
        self.assertTrue(self.cr.entered.wait(WAIT))
        c2 = SimulatedController(self.core, 'sim-terminal')
        c2.connect()
        c2.refresh()
        try:
            out = c2.confirm('mode.request', {'target': 'performance'})
            self.assertEqual(out.outcome, 'accepted')
        finally:
            self.cr.hold.set()
        r = finish(self, t, box)
        self.assertEqual((r.outcome, r.reason), ('rejected', 'STALE_EPOCH'))
        self.assertNotIn('Late', self.cr.names)
        self.assertEqual(self.app.mode, P)

    def test_a_failed_quiescence_never_produces_performance(self):
        self.c.confirm('mode.request', {'target': 'creative'})
        self.c.refresh()
        self.cr.fail_quiesce = True
        r = self.c.confirm('mode.request', {'target': 'performance'})
        self.assertEqual((r.outcome, r.reason), ('rejected', 'CANNOT_QUIESCE'))
        self.assertEqual(self.app.mode, C)

    def test_a_provider_exception_leaves_nothing_admitted(self):
        self.c.confirm('mode.request', {'target': 'creative'})
        self.c.refresh()

        def boom(*a):
            raise RuntimeError('provider defect with /secret/path')
        self.cr.handle = boom
        self.cr.prepare = boom
        r = self.c.send('draft.create', {'name': 'X'})
        self.assertEqual(r.reason, 'INTERNAL_ERROR')
        self.assertNotIn('secret', r.detail)
        self.assertEqual(self.app.transactions_active, 0)


class PumpIndependenceTests(unittest.TestCase):           # F06 snapshot delivery
    def test_a_stalled_sink_never_blocks_the_physical_path_and_another_sink_is_served_by_its_own_pump(self):
        core, app, _ = make_core()
        gate, entered = threading.Event(), threading.Event()

        class Stalled:
            def offer(self, message):
                entered.set()
                gate.wait(WAIT)
        c1 = SimulatedController(core, sink=Stalled())
        c1.connect()
        c2 = SimulatedController(core, 'sim-terminal')
        c2.connect()
        t, box = run(core.pump, c1.session)
        self.assertTrue(entered.wait(WAIT))
        g, gbox = run(app.execute, 'go')
        g.join(2.0)
        self.assertFalse(g.is_alive())
        t2, box2 = run(core.pump, c2.session)
        t2.join(2.0)
        self.assertFalse(t2.is_alive(), 'one stalled consumer starved another consumer driven by its own pump')
        gate.set()
        finish(self, t, box)


class FakeGateFs(ConfigFs):
    """A filesystem whose chosen step blocks until released; used to stop a transaction mid-flight."""

    def __init__(self):
        self.block = None
        self.entered, self.release = threading.Event(), threading.Event()

    def _maybe(self, step):
        if self.block == step:
            self.block = None
            self.entered.set()
            self.release.wait(WAIT)

    def read(self, path):
        self._maybe('read')
        return super().read(path)

    def write_temp(self, path, data):
        self._maybe('write_temp')
        return super().write_temp(path, data)


class ManagementFixture(unittest.TestCase):
    def setUp(self, fs=None):
        self.path, _ = temp_config(self)
        self.fs = fs or FakeGateFs()
        self.svc = ConfigService(self.path, fs=self.fs)
        self.core, self.app, self.player = make_core(modes=(P, M), config=self.svc)
        self.c = SimulatedController(self.core)
        self.c.connect()
        self.assertEqual(self.c.confirm('mode.request', {'target': 'management'}).outcome, 'accepted')
        self.c.refresh()

    def text(self):
        with open(self.path, encoding='utf-8') as f:
            return f.read()

    def stage(self, c=None, level='DEBUG'):
        c = c or self.c
        r = c.send('config.stage', {'changes': {'logging.level': level}}, expect={'config': self.svc.revision()})
        self.assertEqual(r.outcome, 'accepted', (r.reason, r.detail))
        return r.result['proposal']

    def first_step(self, op, payload, c=None):
        c = c or self.c
        r = c.send(op, payload, expect={'config': self.svc.revision()})
        self.assertEqual(r.reason, 'CONFIRMATION_REQUIRED')
        return r.result['confirmation_token']

    def confirmed(self, op, payload, token, c=None):
        c = c or self.c
        return c.send(op, payload, expect={'config': self.svc.revision()}, confirmation=token)


class ConfigurationTransactionTests(ManagementFixture):   # F02
    def test_a_mode_change_during_preparation_means_the_apply_is_refused_and_nothing_is_written(self):
        pid = self.stage()
        token = self.first_step('config.apply', {'proposal_id': pid})
        before = self.text()
        self.fs.block = 'read'
        t, box = run(self.confirmed, 'config.apply', {'proposal_id': pid}, token)
        self.assertTrue(self.fs.entered.wait(WAIT))
        out = self.app.request_mode(P, quiesce_creative=lambda: True)     # allowed or refused, never both effects
        self.fs.release.set()
        r = finish(self, t, box)
        if out.accepted:
            self.assertEqual(self.app.mode, P)
            self.assertEqual(r.outcome, 'rejected', 'a confirmed apply crossed into PERFORMANCE')
            self.assertEqual(self.text(), before)
        else:
            self.assertEqual(self.app.mode, M)

    def test_a_mode_change_during_an_admitted_transaction_is_refused_and_the_apply_completes(self):
        pid = self.stage()
        token = self.first_step('config.apply', {'proposal_id': pid})
        self.fs.block = 'write_temp'
        t, box = run(self.confirmed, 'config.apply', {'proposal_id': pid}, token)
        self.assertTrue(self.fs.entered.wait(WAIT))
        out = self.app.request_mode(P, quiesce_creative=lambda: True)
        self.assertFalse(out.accepted)
        self.assertEqual(out.message, 'NOT_IDLE')
        self.assertEqual(self.app.mode, M)
        self.fs.release.set()
        self.assertEqual(finish(self, t, box).outcome, 'accepted')
        self.assertIn('DEBUG', self.text())
        self.assertEqual(self.app.transactions_active, 0)
        self.assertTrue(self.app.request_mode(P, quiesce_creative=lambda: True).accepted)

    def test_a_confirmed_rollback_cannot_cross_into_performance(self):
        pid = self.stage()
        tok = self.first_step('config.apply', {'proposal_id': pid})
        self.assertEqual(self.confirmed('config.apply', {'proposal_id': pid}, tok).outcome, 'accepted')
        rtok = self.first_step('config.rollback', {})
        self.fs.block = 'write_temp'
        t, box = run(self.confirmed, 'config.rollback', {}, rtok)
        self.assertTrue(self.fs.entered.wait(WAIT))
        self.assertFalse(self.app.request_mode(P, quiesce_creative=lambda: True).accepted)
        self.fs.release.set()
        self.assertEqual(finish(self, t, box).outcome, 'accepted')

    def test_physical_commands_never_wait_for_configuration_disk_io(self):
        pid = self.stage()
        token = self.first_step('config.apply', {'proposal_id': pid})
        self.fs.block = 'write_temp'
        t, box = run(self.confirmed, 'config.apply', {'proposal_id': pid}, token)
        self.assertTrue(self.fs.entered.wait(WAIT))
        g, gbox = run(self.app.execute, 'go')
        g.join(2.0)
        self.assertFalse(g.is_alive(), 'a physical command waited for configuration I/O')
        self.assertFalse(gbox[0].accepted)    # not PERFORMANCE: the epoch and mode fence refuse it, promptly
        self.fs.release.set()
        finish(self, t, box)

    def test_disconnect_after_admission_still_completes_and_disconnect_before_drops_the_proposal(self):
        pid = self.stage()
        token = self.first_step('config.apply', {'proposal_id': pid})
        self.fs.block = 'write_temp'
        t, box = run(self.confirmed, 'config.apply', {'proposal_id': pid}, token)
        self.assertTrue(self.fs.entered.wait(WAIT))
        self.c.disconnect()
        self.fs.release.set()
        self.assertEqual(finish(self, t, box).outcome, 'accepted')
        self.assertIn('DEBUG', self.text())

    def test_a_disconnect_before_admission_applies_nothing(self):
        pid = self.stage()
        token = self.first_step('config.apply', {'proposal_id': pid})
        before = self.text()
        pause = PauseAfterReservation(self.core)
        t, box = run(self.confirmed, 'config.apply', {'proposal_id': pid}, token)
        self.assertTrue(pause.reached.wait(WAIT))
        self.c.disconnect()
        pause.release.set()
        self.assertEqual(finish(self, t, box).reason, 'SESSION_INVALID')
        self.assertEqual(self.text(), before)

    def test_another_session_cannot_discard_or_apply_the_proposal(self):
        pid = self.stage()
        c2 = SimulatedController(self.core, 'sim-terminal')
        c2.connect()
        c2.refresh()
        r = c2.send('config.discard')
        self.assertEqual((r.outcome, r.reason), ('rejected', 'NO_STAGED_CHANGE'))
        self.assertIsNotNone(self.svc.staged_status(self.app.control_epoch, self.c.session))
        r = c2.send('config.apply', {'proposal_id': pid}, expect={'config': self.svc.revision()})
        self.assertEqual(r.reason, 'NO_STAGED_CHANGE')
        self.assertEqual(self.c.send('config.discard').outcome, 'accepted')

    def test_a_delayed_status_read_with_an_obsolete_epoch_cannot_clear_a_newer_proposal(self):
        self.stage()
        epoch = self.app.control_epoch
        self.assertIsNone(self.svc.staged_status(epoch - 1, self.c.session))
        self.assertIsNotNone(self.svc.staged_status(epoch, self.c.session))

    def test_repeated_stage_discard_apply_is_deterministic_and_releases_every_reservation(self):
        for level in ('DEBUG', 'ERROR', 'WARNING'):
            pid = self.stage(level=level)
            self.assertEqual(self.c.send('config.stage', {'changes': {'logging.level': 'INFO'}},
                                         expect={'config': self.svc.revision()}).reason, 'STAGED_CHANGE_EXISTS')
            self.assertEqual(self.c.send('config.discard').outcome, 'accepted')
            self.assertEqual(self.c.send('config.discard').reason, 'NO_STAGED_CHANGE')
        pid = self.stage(level='ERROR')
        tok = self.first_step('config.apply', {'proposal_id': pid})
        self.assertEqual(self.confirmed('config.apply', {'proposal_id': pid}, tok).outcome, 'accepted')
        self.assertEqual(self.app.transactions_active, 0)


class FaultFs(ConfigFs):
    """Fault injection at every transaction boundary. `fail` maps a 1-based call number of an operation to
    'before' (raise before acting) or 'after' (act, then raise: the directory sync that failed after replace)."""

    def __init__(self, fail=None):
        self.fail, self.calls, self.log = dict(fail or {}), {}, []

    def _hit(self, op):
        self.calls[op] = n = self.calls.get(op, 0) + 1
        mode = self.fail.get((op, n))
        self.log.append((op, n, mode))
        if mode == 'before':
            raise OSError(f'injected {op} {n}')
        return mode

    def write_temp(self, path, data):
        self._hit('write_temp')
        return super().write_temp(path, data)

    def replace(self, tmp, path):
        mode = self._hit('replace')
        os.replace(tmp, path)
        if mode == 'after':
            raise OSError('injected directory sync failure')


class ConfigurationIntegrityTests(unittest.TestCase):     # F03
    def make(self, fail=None):
        self.path, _ = temp_config(self)
        self.fs = FaultFs(fail)
        self.svc = ConfigService(self.path, fs=self.fs)
        with open(self.path, 'rb') as f:
            self.original = f.read()

    def read(self, path=None):
        with open(path or self.path, 'rb') as f:
            return f.read()

    def staged(self, level='DEBUG'):
        r = self.svc.stage('s1', 0, self.svc.revision(), {'logging.level': level})
        self.assertTrue(r.ok, r.detail)
        return r

    def apply(self, r):
        return self.svc.apply('s1', 0, r.data['proposal'], self.svc.revision(), r.data['digest'])

    def test_a_failure_before_any_replacement_leaves_everything_verified_intact(self):
        self.make({('write_temp', 2): 'before'})
        res = self.apply(self.staged())
        self.assertEqual(res.reason, 'CONFIG_APPLY_FAILED')
        self.assertEqual(self.read(), self.original)
        self.assertFalse(os.path.exists(self.path + '.previous'))
        self.assertEqual([f for f in os.listdir(os.path.dirname(self.path)) if '.tmp-' in f], [])

    def test_a_failure_before_the_live_replacement_restores_the_rollback_copy(self):
        self.make({('replace', 2): 'before'})
        res = self.apply(self.staged())
        self.assertEqual(res.reason, 'CONFIG_APPLY_FAILED')
        self.assertEqual(self.read(), self.original)

    def test_a_directory_sync_failure_after_the_live_replacement_restores_and_reports_truthfully(self):
        self.make({('replace', 2): 'after'})
        res = self.apply(self.staged())
        self.assertEqual(res.reason, 'CONFIG_APPLY_FAILED')    # recovery was possible here, so it is verified
        self.assertEqual(self.read(), self.original, 'reported intact while the live file holds the new content')
        self.assertIn('restored', res.detail)

    def test_a_failed_restoration_is_reported_as_recovery_required_and_blocks_further_mutation(self):
        self.make({('replace', 2): 'after', ('replace', 3): 'before'})
        res = self.apply(self.staged())
        self.assertEqual(res.reason, 'CONFIG_RECOVERY_REQUIRED')
        self.assertNotIn('intact', res.detail)
        self.assertEqual(self.svc.stage('s1', 0, self.svc.revision(), {'logging.level': 'ERROR'}).reason,
                         'CONFIG_RECOVERY_REQUIRED')
        self.assertEqual(self.svc.rollback(self.svc.revision()).reason, 'CONFIG_RECOVERY_REQUIRED')

    def test_a_fresh_service_after_a_failed_transaction_reads_the_real_files(self):
        self.make({('replace', 2): 'after', ('replace', 3): 'before'})
        self.apply(self.staged())
        fresh = ConfigService(self.path, fs=ConfigFs())
        self.assertEqual(fresh.revision(), revision_of(self.read()))
        self.assertTrue(fresh.inspect().ok)
        self.assertTrue(self.svc.reconcile().ok)       # the maintainer's explicit reconciliation

    def test_a_failure_restoring_the_rollback_copy_never_claims_the_previous_state_is_known(self):
        self.make({('replace', 2): 'after', ('replace', 4): 'before'})
        res = self.apply(self.staged())
        self.assertEqual(self.read(), self.original)
        self.assertEqual(res.reason, 'CONFIG_APPLY_FAILED')
        self.assertNotIn('rollback copy is intact', res.detail)

    def test_the_bytes_that_were_validated_are_the_bytes_that_are_committed(self):
        self.make()
        r = self.staged('ERROR')
        res = self.apply(r)
        self.assertTrue(res.ok)
        self.assertEqual(self.svc.revision(), res.data['revision'])
        self.assertEqual(self.read(self.path + '.previous'), self.original)

    def test_rollback_applies_exactly_the_previous_configuration_that_was_confirmed(self):
        self.make()
        self.assertTrue(self.apply(self.staged()).ok)
        pinned = revision_of(self.read(self.path + '.previous'))
        with open(self.path + '.previous', 'ab') as f:
            f.write(b'\n# tampered after confirmation\n')
        res = self.svc.rollback(self.svc.revision(), pinned)
        self.assertEqual(res.reason, 'REVISION_CONFLICT')
        self.assertIn(b'DEBUG', self.read())

    def test_repeated_changes_keep_one_bounded_rollback_copy_and_no_temporaries(self):
        self.make()
        for level in ('DEBUG', 'ERROR', 'WARNING', 'DEBUG'):
            self.assertTrue(self.apply(self.staged(level)).ok)
        names = sorted(os.listdir(os.path.dirname(self.path)))
        self.assertEqual([n for n in names if n.startswith('cue.yaml')], ['cue.yaml', 'cue.yaml.previous'])

    def test_a_protected_setting_cannot_change_through_rollback_even_with_a_pinned_target(self):
        self.make()
        self.assertTrue(self.apply(self.staged()).ok)
        prev = self.read(self.path + '.previous').replace(b'null_sink', b'alsa')
        with open(self.path + '.previous', 'wb') as f:
            f.write(prev)
        res = self.svc.rollback(self.svc.revision(), revision_of(prev))
        self.assertIn(res.reason, ('SETTING_NOT_MANAGEABLE', 'NO_PREVIOUS_CONFIGURATION'))


class ConfigurationRollbackRaceTests(ManagementFixture):  # F03b through the protocol
    def test_a_previous_configuration_substituted_between_confirmation_and_execution_is_refused(self):
        class SwapFs(FakeGateFs):
            swap = None
            armed = False

            def read(inner, path):
                if inner.armed and path.endswith('.previous') and inner.swap:
                    inner.armed = False
                    with open(path, 'wb') as f:
                        f.write(inner.swap)
                return super().read(path)
        fs = SwapFs()
        ManagementFixture.setUp(self, fs)
        pid = self.stage()
        tok = self.first_step('config.apply', {'proposal_id': pid})
        self.assertEqual(self.confirmed('config.apply', {'proposal_id': pid}, tok).outcome, 'accepted')
        rtok = self.first_step('config.rollback', {})
        with open(self.path + '.previous', 'rb') as f:
            fs.swap = f.read() + b'\n# substituted\n'
        live_before = self.text()
        reads = []
        orig = fs.read

        def counting(path):
            if path.endswith('.previous'):
                reads.append(path)
                fs.armed = len(reads) > 1       # the token check read it once; the execution read is swapped
            return orig(path)
        fs.read = counting
        r = self.confirmed('config.rollback', {}, rtok)
        self.assertEqual((r.outcome, r.reason), ('rejected', 'REVISION_CONFLICT'))
        self.assertEqual(self.text(), live_before)


class SnapshotStreamTests(unittest.TestCase):             # F04
    def setUp(self):
        self.core, self.app, self.player = make_core(modes=(P, M))
        self.c = SimulatedController(self.core)
        self.c.connect()

    def test_a_snapshot_from_a_disconnected_session_cannot_become_authoritative_again(self):
        old = self.core.snapshot(self.c.session)
        self.assertEqual(self.c.link.view().headline, 'READY')
        self.c.disconnect()
        self.app.execute('go')
        self.c.connect()
        self.assertEqual(self.c.link.view().headline, 'STARTING')
        self.c.link.update(old)
        v = self.c.link.view()
        self.assertEqual(v.headline, 'STARTING')
        self.assertEqual(v.snapshot['session'], self.c.session)

    def test_snapshots_after_connection_loss_are_ignored_until_a_new_session_is_established(self):
        late = self.core.snapshot(self.c.session)
        self.c.disconnect()
        self.c.link.update(late)
        self.assertEqual(self.c.link.view().link, 'lost')

    def test_a_snapshot_of_an_older_application_instance_is_refused(self):
        other, _, _ = make_core(instance='i-other')
        c2 = SimulatedController(other)
        c2.connect()
        before = self.c.link.view()
        self.c.link.update(other.snapshot(c2.session))
        self.assertEqual(self.c.link.view(), before)

    def test_a_reordered_snapshot_in_the_current_session_is_ignored(self):
        s1 = self.core.snapshot(self.c.session)
        s2 = self.core.snapshot(self.c.session)
        self.c.link.update(s2)
        self.c.link.update(s1)
        self.assertEqual(self.c.link.view().snapshot['seq'], s2['seq'])

    def test_a_genuine_new_session_starts_with_a_fresh_low_sequence(self):
        for _ in range(5):
            self.c.refresh()
        self.c.disconnect()
        self.c.connect()
        self.assertEqual(self.c.link.view().link, 'live')
        self.assertEqual(self.c.link.view().snapshot['seq'], 1)

    def test_a_malformed_snapshot_never_raises_replaces_state_or_refreshes_freshness(self):
        good = self.core.snapshot(self.c.session)
        self.c.link.update(good)
        base = self.c.link.view()
        bad = []
        for path, value in (('appliance.state', 5), ('appliance.state', 'exploding'), ('mode', 'party'),
                            ('mode', None), ('session', 7), ('epoch', -1), ('epoch', 'x'), ('seq', 'a'),
                            ('state_revision', 'x'), ('appliance', 'ready'), ('operations', []),
                            ('capabilities', 3), ('safely_idle', 'yes'), ('domain', 7), ('config', None)):
            m = __import__('copy').deepcopy(good)
            m['seq'] = good['seq'] + 1 + len(bad)
            node, key = m, path
            while '.' in key:
                head, key = key.split('.', 1)
                node = node[head]
            node[key] = value
            bad.append(m)
        for m in bad:
            v = self.c.link.update(m)                     # must not raise
            self.assertEqual(v.snapshot, base.snapshot, m)
        self.assertEqual(self.c.link.view().snapshot['seq'], good['seq'])

    def test_unsupported_versions_stay_distinguishable_from_malformed_ones(self):
        m = self.core.snapshot(self.c.session)
        m['version'] = 99
        m['seq'] += 1
        v = self.c.link.update(m)
        self.assertEqual((v.link, v.rejected), ('live', 'incompatible'))   # the accepted state is untouched
        m2 = self.core.snapshot(self.c.session)
        m2['appliance']['state'] = 7
        self.assertEqual(self.c.link.update(m2).rejected, 'invalid')
        self.assertEqual(SnapshotLink().update(m).link, 'incompatible')
        self.assertEqual(SnapshotLink().update(m2).link, 'invalid')

    def test_the_receiver_owns_what_it_accepted(self):
        c2 = SimulatedController(self.core, 'sim-terminal')
        c2.connect()
        msg = self.core.snapshot(c2.session)
        c2.take(msg)
        msg['appliance']['state'] = 'playing'              # the caller mutates what it handed over
        self.assertEqual(c2.link.view().snapshot['appliance']['state'], 'ready')
        with self.assertRaises(TypeError):
            c2.link.view().snapshot['appliance']['state'] = 'playing'
        with self.assertRaises(TypeError):
            c2.link.view().snapshot['mode'] = 'creative'

    def test_a_snapshot_is_one_coherent_view_of_a_single_mode_and_revision(self):
        cr = SimulatedCreative()
        core, app, _ = make_core(modes=(P, C), creative=cr)
        c = SimulatedController(core)
        c.connect()
        stop = threading.Event()
        bad = []

        def flip():
            for i in range(60):
                target = 'creative' if i % 2 == 0 else 'performance'
                c.refresh()
                r = c.confirm('mode.request', {'target': target})
            stop.set()
        t, box = run(flip)
        reader = SimulatedController(core, 'sim-terminal')
        reader.connect()
        while not stop.is_set():
            s = core.snapshot(reader.session)
            admitted = set(s['operations']['admitted'])
            creative_ops = {'layer.add', 'capture.start'}
            if s['mode'] == 'creative' and not creative_ops <= admitted:
                bad.append(('creative without creative operations', s['epoch']))
            if s['mode'] == 'performance' and creative_ops & admitted:
                bad.append(('performance with creative operations', s['epoch']))
        finish(self, t, box)
        self.assertEqual(bad, [])


class RevisionTests(unittest.TestCase):                    # F05
    def setUp(self):
        self.cr = SimulatedCreative()
        self.core, self.app, _ = make_core(modes=(P, C, M), creative=self.cr)
        self.cr.app = self.app
        self.c = SimulatedController(self.core)
        self.c.connect()

    def go(self, mode):
        self.assertEqual(self.c.confirm('mode.request', {'target': mode}).outcome, 'accepted')
        self.c.refresh()

    def test_the_snapshot_exposes_the_domain_revision_and_a_domain_response_carries_it(self):
        self.go('creative')
        self.assertEqual(self.c.snapshot['domain'], {'supported': True, 'revision': self.cr.rev})
        r = self.c.send('layer.lock', {'layer_id': 'l1'}, expect={'domain': self.cr.rev})
        self.assertEqual(r.outcome, 'accepted')
        self.assertEqual(r.domain_revision, self.cr.rev)
        self.assertEqual(r.to_message()['domain_revision'], self.cr.rev)

    def test_without_a_domain_capability_the_revision_is_explicitly_absent(self):
        core, _, _ = make_core()
        c = SimulatedController(core)
        c.connect()
        self.assertEqual(c.snapshot['domain'], {'supported': False, 'revision': None})
        self.assertIsNone(c.send('inspect.status').domain_revision)

    def test_a_stale_or_missing_domain_revision_is_refused(self):
        self.go('creative')
        self.assertEqual(self.c.send('layer.lock', {'layer_id': 'l1'}).reason, 'REVISION_REQUIRED')
        self.assertEqual(self.c.send('layer.lock', {'layer_id': 'l1'}, expect={'domain': 0}).reason,
                         'REVISION_CONFLICT')

    def test_publication_needs_a_fresh_revision_and_an_explicit_confirmation(self):
        self.go('management')
        r = self.c.send('song.publish', {'draft_id': 'd1'})
        self.assertEqual(r.reason, 'REVISION_REQUIRED')
        r = self.c.send('song.publish', {'draft_id': 'd1'}, expect={'domain': self.cr.rev})
        self.assertEqual(r.reason, 'CONFIRMATION_REQUIRED')
        self.assertEqual([c for c in self.cr.calls if c[0] == 'song.publish'], [])

    def test_a_confirmation_does_not_survive_an_intervening_revision_or_another_payload(self):
        self.go('management')
        first = self.c.send('song.publish', {'draft_id': 'd1'}, expect={'domain': self.cr.rev})
        tok = first.result['confirmation_token']
        self.cr.rev += 1
        r = self.c.send('song.publish', {'draft_id': 'd1'}, expect={'domain': self.cr.rev}, confirmation=tok)
        self.assertEqual(r.reason, 'CONFIRMATION_INVALID')
        first = self.c.send('song.publish', {'draft_id': 'd1'}, expect={'domain': self.cr.rev})
        r = self.c.send('song.publish', {'draft_id': 'd2'}, expect={'domain': self.cr.rev},
                        confirmation=first.result['confirmation_token'])
        self.assertEqual(r.reason, 'CONFIRMATION_INVALID')

    def test_a_confirmation_is_single_use_even_when_the_revision_did_not_advance(self):
        self.go('management')
        self.cr.advance = False
        exp = {'domain': self.cr.rev}
        first = self.c.send('asset.delete', {'asset_id': 'a1'}, expect=exp)
        tok = first.result['confirmation_token']
        r1 = self.c.send('asset.delete', {'asset_id': 'a1'}, expect=exp, confirmation=tok)
        self.assertEqual(r1.outcome, 'accepted')
        r2 = self.c.send('asset.delete', {'asset_id': 'a1'}, expect=exp, confirmation=tok)
        self.assertEqual(r2.reason, 'CONFIRMATION_INVALID')
        self.assertEqual(len([c for c in self.cr.calls if c[0] == 'asset.delete']), 1)

    def test_a_confirmation_does_not_cross_sessions(self):
        self.go('management')
        exp = {'domain': self.cr.rev}
        first = self.c.send('asset.delete', {'asset_id': 'a1'}, expect=exp)
        c2 = SimulatedController(self.core, 'sim-terminal')
        c2.connect()
        c2.refresh()
        self.assertEqual(c2.send('asset.delete', {'asset_id': 'a1'}, expect=exp,
                                 confirmation=first.result['confirmation_token']).reason, 'CONFIRMATION_INVALID')

    def test_capture_needs_a_really_armed_target(self):
        self.go('creative')
        self.assertEqual(self.c.send('capture.start', {'slot_id': 'not-armed'}).reason, 'NOT_ARMED')
        self.assertEqual(self.c.send('capture.start', {'slot_id': 'bad id!'}).reason, 'INVALID_PAYLOAD')
        self.assertIsNone(self.cr.foreground)
        self.assertEqual(self.c.send('capture.start').reason, 'NOT_ARMED')
        self.assertEqual(self.c.send('session.arm', {'session_id': 's1'}).outcome, 'accepted')
        self.assertEqual(self.c.send('slot.arm', {'session_id': 's1', 'slot_id': 'slot1'}).outcome, 'accepted')
        self.assertEqual(self.c.send('capture.start', {'slot_id': 'slot2'}).reason, 'NOT_ARMED')
        self.assertEqual(self.c.send('capture.start', {'slot_id': 'slot1'}).outcome, 'accepted')
        self.assertEqual(self.c.send('capture.start', {'slot_id': 'slot1'}).reason, 'SESSION_STATE_INVALID')
        self.assertEqual(self.c.send('capture.stop').outcome, 'accepted')
        self.assertEqual(self.c.send('capture.stop').reason, 'SESSION_STATE_INVALID')

    def test_generation_is_refused_while_a_capture_is_active_in_a_batch_session(self):
        self.go('creative')
        self.c.send('session.arm', {'session_id': 's1'})
        self.c.send('slot.arm', {'session_id': 's1', 'slot_id': 'slot1'})
        self.assertEqual(self.c.send('capture.start', {'slot_id': 'slot1'}).outcome, 'accepted')
        r = self.c.send('generation.queue', {'scope': 'cue'}, expect={'domain': self.cr.rev})
        self.assertEqual(r.reason, 'OPERATION_STATE_INVALID')
        self.assertEqual(self.cr.background + self.cr.pending, [])

    def test_unavailable_capabilities_never_report_success(self):
        core, app, _ = make_core(modes=(P, M))
        c = SimulatedController(core)
        c.connect()
        c.confirm('mode.request', {'target': 'management'})
        c.refresh()
        r = c.send('asset.delete', {'asset_id': 'a'}, expect={'domain': 1})
        self.assertEqual(r.outcome, 'unavailable')

    def test_every_operation_that_depends_on_a_revision_declares_it(self):
        from cue.controller.operations import OPERATIONS
        for op in ('song.publish', 'setlist.manage', 'draft.approve', 'asset.delete', 'instrument.remove'):
            self.assertIn('domain', OPERATIONS[op].expects, op)
            self.assertTrue(OPERATIONS[op].confirm or op in ('draft.approve', 'setlist.manage'), op)
        self.assertTrue(OPERATIONS['song.publish'].confirm)


class IdentifierListTests(unittest.TestCase):              # F07
    BAD = ({}, [], None, 3, True, 'bad id!', '', 'x' * 65, [{}], [[]], [None], [1], [True], ['bad id!'],
           ['dup', 'dup'], [], ['a'] * 17, {'a': 1}, 1.5, [1.5], ['a', {}], ['a', ['b']])

    def setUp(self):
        self.cr = SimulatedCreative()
        self.core, self.app, _ = make_core(modes=(P, C), creative=self.cr)
        self.cr.app = self.app
        self.c = SimulatedController(self.core)
        self.c.connect()
        self.c.confirm('mode.request', {'target': 'creative'})
        self.c.refresh()

    def test_every_malformed_identifier_list_is_a_validation_refusal_not_an_internal_error(self):
        for field, op, extra in (('job_ids', 'job.cancel_pending', {}), ('candidate_ids', 'candidate.compare', {})):
            for bad in self.BAD:
                with self.subTest(field=field, value=repr(bad)):
                    before = (list(self.cr.calls), self.cr.rev)
                    r = self.c.send(op, {field: bad, **extra})
                    self.assertIn(r.reason, ('INVALID_PAYLOAD', 'MESSAGE_LIMIT_EXCEEDED'), r.detail)
                    self.assertEqual((list(self.cr.calls), self.cr.rev), before)
        for bad in ([{}], [[]], [None], [3], ['bad id!'], ['a', 'a'], [], ['a'] * 17):
            with self.subTest(field='cue_ids', value=repr(bad)):
                r = self.c.send('generation.queue', {'scope': 'subset', 'cue_ids': bad},
                                expect={'domain': self.cr.rev})
                self.assertIn(r.reason, ('INVALID_PAYLOAD', 'MESSAGE_LIMIT_EXCEEDED'), r.detail)

    def test_valid_distinct_identifiers_are_still_accepted(self):
        self.assertEqual(self.c.send('candidate.compare', {'candidate_ids': ['c1', 'c2']}).outcome, 'accepted')
        r = self.c.send('job.cancel_pending', {'job_ids': ['j1']})
        self.assertEqual(r.reason, 'JOB_NOT_FOUND')

    def test_no_payload_field_can_reach_an_internal_error_with_hostile_values(self):
        from cue.controller.operations import FIELDS, OPERATIONS
        hostile = ({}, [{}], [[]], None, [None], 1e308, -1, True, '\x00', ['‮'], {'a': {}})
        for name in sorted(FIELDS):
            op = next((o for o in OPERATIONS.values() if name in o.required + o.optional and o.exposed), None)
            if op is None:
                continue
            for v in hostile:
                payload = {k: 'x1' for k in op.required}
                payload[name] = v
                m = self.c.message(op.id, payload, expect=({'domain': self.cr.rev} if 'domain' in op.expects else None))
                r = self.core.submit(m)
                self.assertNotEqual(r.reason, 'INTERNAL_ERROR', (op.id, name, v))


class ExecutionBoundaryTests(unittest.TestCase):          # F06 cross-cutting: nothing slow under the lock
    def test_slow_provider_calls_never_run_under_the_arbitration_lock_and_commits_always_do(self):
        cr = SimulatedCreative()
        core, app, _ = make_core(modes=(P, M, C), creative=cr)
        cr.app = app
        c = SimulatedController(core)
        c.connect()
        c.confirm('mode.request', {'target': 'management'})
        c.refresh()
        exp = {'domain': cr.rev}
        c.confirm('asset.delete', {'asset_id': 'a1'}, expect=exp)
        c.confirm('mode.request', {'target': 'performance'})
        seen = dict()
        for name, owned in cr.owned:
            seen.setdefault(name, set()).add(owned)
        self.assertEqual(seen['prepare'], {False})
        self.assertEqual(seen['consequences'], {False})
        self.assertEqual(seen['handle'], {True})

    def test_a_slow_quiescence_does_not_hold_the_lock_and_cannot_produce_a_false_performance(self):
        cr = SimulatedCreative()
        core, app, player = make_core(modes=(P, C), creative=cr)
        cr.app = app
        c = SimulatedController(core)
        c.connect()
        c.confirm('mode.request', {'target': 'creative'})
        c.refresh()
        cr.quiesce_hold = threading.Event()
        first = c.send('mode.request', {'target': 'performance'})
        tok = first.result['confirmation_token']
        t, box = run(lambda: c.send('mode.request', {'target': 'performance'}, confirmation=tok))
        self.assertTrue(cr.quiesce_entered.wait(WAIT))
        s, sbox = run(app.snapshot)
        s.join(2.0)
        self.assertFalse(s.is_alive(), 'the arbitration lock was held during quiescence')
        c2 = SimulatedController(core, 'sim-terminal')
        c2.connect()
        c2.refresh()
        cr.leak_after_quiesce = True     # creative work starts right after the slow quiescence finished
        cr.quiesce_hold.set()
        r = finish(self, t, box)
        self.assertEqual((r.outcome, r.reason), ('rejected', 'CANNOT_QUIESCE'))
        self.assertEqual(app.mode, C)

    def test_configuration_io_never_runs_under_the_arbitration_lock(self):
        path, _ = temp_config(self)
        probes = []

        class ProbeFs(ConfigFs):
            def read(inner, p):
                probes.append(app._lock._is_owned())
                return super().read(p)

            def write_temp(inner, p, data):
                probes.append(app._lock._is_owned())
                return super().write_temp(p, data)

            def replace(inner, tmp, p):
                probes.append(app._lock._is_owned())
                return super().replace(tmp, p)
        svc = ConfigService(path, fs=ProbeFs())
        core, app, _ = make_core(modes=(P, M), config=svc)
        c = SimulatedController(core)
        c.connect()
        c.confirm('mode.request', {'target': 'management'})
        c.refresh()
        pid = c.send('config.stage', {'changes': {'logging.level': 'DEBUG'}}, expect={'config': svc.revision()})
        pid = pid.result['proposal']
        exp = {'config': svc.revision()}
        self.assertEqual(c.confirm('config.apply', {'proposal_id': pid}, expect=exp).outcome, 'accepted')
        c.send('config.discard')
        core.snapshot(c.session)
        self.assertGreater(len(probes), 10)
        self.assertEqual(set(probes), {False})

    def test_an_exploratory_session_may_queue_generation_while_capturing(self):
        cr = SimulatedCreative()
        core, app, _ = make_core(modes=(P, C), creative=cr)
        cr.app = app
        c = SimulatedController(core)
        c.connect()
        c.confirm('mode.request', {'target': 'creative'})
        c.refresh()
        self.assertEqual(c.send('session.create', {'name': 'jam', 'kind': 'exploratory'}).outcome, 'accepted')
        cr.kinds['s1'] = 'exploratory'
        c.send('session.arm', {'session_id': 's1'})
        c.send('slot.arm', {'session_id': 's1', 'slot_id': 'slot1'})
        self.assertEqual(c.send('capture.start', {'slot_id': 'slot1'}).outcome, 'accepted')
        r = c.send('generation.queue', {'scope': 'cue'}, expect={'domain': cr.rev})
        self.assertEqual(r.outcome, 'in_progress')

    def test_every_response_carries_enough_revision_information_for_the_next_operation(self):
        cr = SimulatedCreative()
        core, app, _ = make_core(modes=(P, C), creative=cr)
        c = SimulatedController(core)
        c.connect()
        c.confirm('mode.request', {'target': 'creative'})
        r = c.send('inspect.library')
        self.assertEqual((r.mode, r.epoch, r.domain_revision), ('creative', app.control_epoch, cr.rev))
        self.assertIsNotNone(r.state_revision)
        m = r.to_message()
        self.assertEqual({k: m[k] for k in ('epoch', 'state_revision', 'config_revision', 'domain_revision')},
                         {'epoch': app.control_epoch, 'state_revision': core.state_revision,
                          'config_revision': None, 'domain_revision': cr.rev})


if __name__ == '__main__':
    unittest.main()
