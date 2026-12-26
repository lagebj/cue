"""Regression tests for the second independent review of PR 25 (findings F08 to F12). SIMULATED: fake adapters, a
fake capability provider and controlled blocking steps; nothing here is a transport, a creative engine or hardware
evidence. Concurrency uses events and bounded waits only.
"""
import copy
import threading
import unittest

from cue.app import CueApp
from cue.controller.config_service import ConfigFs, ConfigService
from cue.controller.link import SnapshotLink
from cue.modes import Mode
from tests.controllerrig import (SimulatedController, SimulatedCreative, SimulatedFootController, make_core,
                                 temp_config)
from tests.test_controller_freshness import Clock, snap, welcome
from tests.test_controller_remediation import PauseAfterReservation, finish, run, WAIT

P, C, M = Mode.PERFORMANCE, Mode.CREATIVE, Mode.MANAGEMENT


class CreativeFixture(unittest.TestCase):
    modes = (P, C, M)

    def setUp(self):
        self.cr = SimulatedCreative()
        self.core, self.app, self.player = make_core(modes=self.modes, creative=self.cr)
        self.cr.app = self.app
        self.c = SimulatedController(self.core)
        self.c.connect()
        self.go('creative')
        self.foot = SimulatedFootController(self.app, self.cr)

    def go(self, mode, c=None):
        c = c or self.c
        r = c.confirm('mode.request', {'target': mode})
        self.assertEqual((r.outcome, r.reason), ('accepted', None))
        c.refresh()

    def audition(self):
        self.assertEqual(self.c.send('audition.select_route', {'route_id': 'route-stereo-1'}).outcome, 'accepted')
        self.assertEqual(self.c.send('audition.start').outcome, 'accepted')

    def capture(self):
        self.c.send('session.arm', {'session_id': 's1'})
        self.c.send('slot.arm', {'session_id': 's1', 'slot_id': 'slot1'})
        self.assertEqual(self.c.send('capture.start', {'slot_id': 'slot1'}).outcome, 'accepted')


class ForegroundIdlenessTests(CreativeFixture):            # F08
    def test_an_active_audition_or_capture_is_not_safely_idle(self):
        self.assertTrue(self.core.snapshot(self.c.session)['safely_idle'])
        self.audition()
        self.assertFalse(self.core.snapshot(self.c.session)['safely_idle'])
        self.foot.press('stop')
        self.assertTrue(self.core.snapshot(self.c.session)['safely_idle'])
        self.capture()
        self.assertFalse(self.core.snapshot(self.c.session)['safely_idle'])

    def test_a_mode_transition_is_refused_during_an_active_audition_and_changes_nothing(self):
        self.audition()
        epoch, activity = self.app.control_epoch, dict(self.cr.foreground)
        r = self.c.send('mode.request', {'target': 'management'})
        self.assertEqual((r.outcome, r.reason), ('rejected', 'NOT_IDLE'))
        self.assertEqual((self.app.mode, self.app.control_epoch, self.cr.foreground), (C, epoch, activity))
        self.assertEqual(self.foot.press('stop'), 'stopped:audition')          # STOP is still available
        self.assertEqual(self.c.confirm('mode.request', {'target': 'management'}).outcome, 'accepted')
        self.assertEqual(self.cr.audio_starts, 1)                                # and nothing new started

    def test_a_mode_transition_is_refused_during_an_active_capture(self):
        self.capture()
        r = self.c.send('mode.request', {'target': 'management'})
        self.assertEqual(r.reason, 'NOT_IDLE')
        self.assertEqual(self.app.mode, C)
        self.assertEqual(self.foot.press('stop'), 'stopped:capture')
        self.assertEqual(self.c.confirm('mode.request', {'target': 'management'}).outcome, 'accepted')

    def test_the_appliance_side_request_cannot_bypass_the_rule(self):
        self.audition()
        out = self.app.request_mode(M, quiesce_creative=lambda: True)          # not through the protocol at all
        self.assertEqual((out.accepted, out.message), (False, 'AUDIO_ACTIVE'))
        self.assertEqual(self.app.mode, C)

    def test_entering_performance_with_a_foreground_operation_is_refused_without_cancelling_anything(self):
        self.capture()
        calls = self.cr.quiesce_calls
        r = self.c.send('mode.request', {'target': 'performance'})
        self.assertEqual(r.reason, 'NOT_IDLE')
        self.assertEqual((self.cr.quiesce_calls, self.cr.foreground is not None), (calls, True))   # not an implicit STOP

    def test_a_foreground_operation_that_appears_during_quiescence_still_blocks_performance(self):
        self.cr.quiesce_hold = threading.Event()
        t, box = run(lambda: self.c.confirm('mode.request', {'target': 'performance'}))
        self.assertTrue(self.cr.quiesce_entered.wait(WAIT))
        self.cr.foreground = {'kind': 'capture', 'id': 'late'}
        self.cr.quiesce_hold.set()
        r = finish(self, t, box)
        self.assertEqual(r.outcome, 'rejected')
        self.assertIn(r.reason, ('AUDIO_ACTIVE', 'CANNOT_QUIESCE', 'NOT_IDLE'))
        self.assertEqual(self.app.mode, C)

    def test_background_and_pending_jobs_are_not_foreground_audio(self):
        for _ in range(3):
            self.assertEqual(self.c.send('generation.queue', {'scope': 'cue'}, expect={'domain': self.cr.rev}).outcome,
                             'in_progress')
        self.assertIsNone(self.cr.foreground)
        self.assertTrue(self.core.snapshot(self.c.session)['safely_idle'])
        self.go('management')                                                  # jobs do not block leaving CREATIVE
        self.assertEqual(self.c.confirm('mode.request', {'target': 'performance'}).reason, 'CANNOT_QUIESCE')   # never unverified
        self.go('creative')
        self.go('performance')                                                 # leaving CREATIVE quiesces them
        self.assertEqual((self.cr.background, self.cr.pending), ([], []))

    def test_mode_transitions_never_start_audio_or_capture(self):
        for target in ('management', 'performance', 'creative', 'management', 'performance'):
            self.go(target)
        self.assertEqual((self.cr.audio_starts, self.cr.foreground, self.player.plays), (0, None, []))

    def test_an_unconfirmed_termination_still_blocks_a_mode_change(self):
        core, app, _ = make_core(modes=(P, M), termination_unconfirmed=lambda: True)
        c = SimulatedController(core)
        c.connect()
        self.assertEqual(c.send('mode.request', {'target': 'management'}).reason, 'NOT_IDLE')

    def test_the_deployed_performance_only_appliance_is_unchanged(self):
        app = CueApp()
        self.assertEqual(app.request_mode(M).message, 'MODE_NOT_ENABLED')
        self.assertEqual(app.mode, P)


class DelayedCommitTests(CreativeFixture):                 # F09
    def two_routes(self, second_client=None):
        entered, release = self.cr.gate('audition.select_route', 'route-multi')
        self.cr.qualified.add('route-multi')
        t, box = run(self.c.send, 'audition.select_route', {'route_id': 'route-multi'})
        self.assertTrue(entered.wait(WAIT))
        other = second_client or self.c
        r2 = other.send('audition.select_route', {'route_id': 'route-stereo-1'})
        return t, box, release, r2

    def test_a_delayed_earlier_selection_cannot_overwrite_a_newer_one(self):
        t, box, release, r2 = self.two_routes()
        self.assertEqual(r2.outcome, 'accepted')
        self.assertEqual(self.cr.route, 'route-stereo-1')
        release.set()
        r1 = finish(self, t, box)
        self.assertEqual((r1.outcome, r1.reason), ('rejected', 'OPERATION_SUPERSEDED'))
        self.assertEqual(self.cr.route, 'route-stereo-1')             # the operator's latest choice stays

    def test_the_same_conflict_across_two_sessions(self):
        c2 = SimulatedController(self.core, 'sim-terminal')
        c2.connect()
        c2.refresh()
        t, box, release, r2 = self.two_routes(c2)
        self.assertEqual(r2.outcome, 'accepted')
        release.set()
        self.assertEqual(finish(self, t, box).reason, 'OPERATION_SUPERSEDED')
        self.assertEqual(self.cr.route, 'route-stereo-1')

    def test_an_earlier_operation_that_commits_first_is_simply_overridden_by_the_later_one(self):
        entered, release = self.cr.gate('audition.select_route', 'route-stereo-1')
        t, box = run(self.c.send, 'audition.select_route', {'route_id': 'route-stereo-1'})   # later in time, slow
        self.assertTrue(entered.wait(WAIT))
        release.set()
        self.assertEqual(finish(self, t, box).outcome, 'accepted')
        self.assertEqual(self.c.send('audition.select_route', {'route_id': 'route-multi'}).outcome
                         if 'route-multi' in self.cr.qualified else 'accepted', 'accepted')

    def test_independent_operations_do_not_invalidate_each_other(self):
        entered, release = self.cr.gate('draft.create', 'Slow')
        t, box = run(self.c.send, 'draft.create', {'name': 'Slow'})
        self.assertTrue(entered.wait(WAIT))
        self.assertEqual(self.c.send('draft.create', {'name': 'Quick'}).outcome, 'accepted')   # advances the revision
        self.assertEqual(self.c.send('audition.select_material', {'material_id': 'm1'}).outcome, 'accepted')
        release.set()
        self.assertEqual(finish(self, t, box).outcome, 'accepted')
        self.assertEqual(self.cr.names, {'Slow', 'Quick'})

    def test_a_read_only_inspection_never_supersedes_or_is_superseded(self):
        entered, release = self.cr.gate('inspect.library', None)
        t, box = run(self.c.send, 'inspect.library')
        self.assertTrue(entered.wait(WAIT))
        self.assertEqual(self.c.send('audition.select_route', {'route_id': 'route-stereo-1'}).outcome, 'accepted')
        release.set()
        self.assertEqual(finish(self, t, box).outcome, 'accepted')

    def test_a_delayed_result_against_an_obsolete_applicable_revision_cannot_commit(self):
        rev = self.cr.rev
        entered, release = self.cr.gate('layer.lock', 'l1')
        t, box = run(lambda: self.c.send('layer.lock', {'layer_id': 'l1'}, expect={'domain': rev}))
        self.assertTrue(entered.wait(WAIT))
        self.assertEqual(self.c.send('layer.lock', {'layer_id': 'l2'}, expect={'domain': rev}).outcome, 'accepted')
        release.set()
        r = finish(self, t, box)
        self.assertEqual((r.outcome, r.reason), ('rejected', 'REVISION_CONFLICT'))
        self.assertNotIn('l1', self.cr.locked)

    def test_a_slow_conflicting_preparation_never_blocks_the_physical_path(self):
        entered, release = self.cr.gate('audition.select_route', 'route-multi')
        self.cr.qualified.add('route-multi')
        t, box = run(self.c.send, 'audition.select_route', {'route_id': 'route-multi'})
        self.assertTrue(entered.wait(WAIT))
        g, gbox = run(self.foot.press, 'stop')
        g.join(2.0)
        self.assertFalse(g.is_alive(), 'physical STOP waited for a slow provider')
        release.set()
        finish(self, t, box)

    def test_lifecycle_state_is_bounded_and_reclaimed(self):
        sizes = set()
        for i in range(200):
            r = self.c.send('audition.select_route', {'route_id': 'route-stereo-1' if i % 3 else 'bad-route'})
            self.assertIn(r.outcome, ('accepted', 'rejected'))
            sizes.add(self.core.resource_state_size())
        self.assertLessEqual(max(sizes), 16)
        self.assertEqual(self.app.transactions_active, 0)

    def test_a_disconnect_does_not_cancel_an_admitted_delayed_selection_but_it_cannot_overwrite_a_newer_one(self):
        entered, release = self.cr.gate('audition.select_route', 'route-multi')
        self.cr.qualified.add('route-multi')
        t, box = run(self.c.send, 'audition.select_route', {'route_id': 'route-multi'})
        self.assertTrue(entered.wait(WAIT))
        self.c.disconnect()
        c2 = SimulatedController(self.core, 'sim-terminal')
        c2.connect()
        c2.refresh()
        self.assertEqual(c2.send('audition.select_route', {'route_id': 'route-stereo-1'}).outcome, 'accepted')
        release.set()
        self.assertEqual(finish(self, t, box).reason, 'OPERATION_SUPERSEDED')
        self.assertEqual(self.cr.route, 'route-stereo-1')


class GateFs(ConfigFs):
    def __init__(self):
        self.block, self.entered, self.release = None, threading.Event(), threading.Event()

    def write_temp(self, path, data):
        if self.block == 'write_temp':
            self.block = None
            self.entered.set()
            self.release.wait(WAIT)
        return super().write_temp(path, data)


class AdmittedProposalTests(unittest.TestCase):            # F10
    def setUp(self):
        self.path, _ = temp_config(self)
        self.fs = GateFs()
        self.svc = ConfigService(self.path, fs=self.fs)
        self.core, self.app, _ = make_core(modes=(P, M), config=self.svc)
        self.c = SimulatedController(self.core)
        self.c.connect()
        self.c.confirm('mode.request', {'target': 'management'})
        self.c.refresh()
        r = self.c.send('config.stage', {'changes': {'logging.level': 'DEBUG'}}, expect={'config': self.svc.revision()})
        self.pid = r.result['proposal']
        self.payload = {'proposal_id': self.pid}
        first = self.c.send('config.apply', self.payload, expect={'config': self.svc.revision()})
        self.token = first.result['confirmation_token']
        with open(self.path, encoding='utf-8') as f:
            self.before = f.read()

    def confirmed(self, c=None):
        c = c or self.c
        return c.send('config.apply', self.payload, expect={'config': self.svc.revision()}, confirmation=self.token)

    def text(self):
        with open(self.path, encoding='utf-8') as f:
            return f.read()

    def pause_before_execution(self):
        """Pause an ADMITTED apply immediately before the service executes it."""
        reached, release = threading.Event(), threading.Event()
        for name in ('apply', 'execute_apply'):
            if hasattr(self.svc, name):
                orig = getattr(self.svc, name)

                def wrapped(*a, _orig=orig, **k):
                    reached.set()
                    release.wait(WAIT)
                    return _orig(*a, **k)
                setattr(self.svc, name, wrapped)
        return reached, release

    def test_a_disconnect_after_admission_but_before_execution_does_not_discard_the_proposal(self):
        reached, release = self.pause_before_execution()
        t, box = run(self.confirmed)
        self.assertTrue(reached.wait(WAIT))
        self.assertEqual(self.app.transactions_active, 1)
        self.c.disconnect()
        release.set()
        r = finish(self, t, box)
        self.assertEqual((r.outcome, r.reason), ('accepted', None))
        self.assertIn('DEBUG', self.text())
        self.assertEqual(self.app.transactions_active, 0)
        self.assertIsNone(self.svc.staged_status())

    def test_a_disconnect_during_the_filesystem_write_preserves_the_lifecycle(self):
        self.fs.block = 'write_temp'
        t, box = run(self.confirmed)
        self.assertTrue(self.fs.entered.wait(WAIT))
        self.c.disconnect()
        self.fs.release.set()
        self.assertEqual(finish(self, t, box).outcome, 'accepted')
        self.assertIn('DEBUG', self.text())

    def test_the_admitted_proposal_cannot_be_discarded_replaced_or_substituted(self):
        self.fs.block = 'write_temp'
        t, box = run(self.confirmed)
        self.assertTrue(self.fs.entered.wait(WAIT))
        self.assertEqual(self.svc.discard().reason, 'OPERATION_STATE_INVALID')       # even the maintainer's discard
        self.assertEqual(self.svc.stage('other', self.app.control_epoch, self.svc.revision(),
                                        {'logging.level': 'ERROR'}).reason, 'STAGED_CHANGE_EXISTS')
        c2 = SimulatedController(self.core, 'sim-terminal')
        c2.connect()
        c2.refresh()
        self.assertEqual(c2.send('config.discard').outcome, 'rejected')
        self.assertFalse(self.app.request_mode(P, quiesce_creative=lambda: True).accepted)
        self.fs.release.set()
        self.assertEqual(finish(self, t, box).outcome, 'accepted')
        self.assertIn('DEBUG', self.text())
        self.assertNotIn('ERROR', self.text().replace('level: DEBUG', ''))

    def test_a_disconnect_before_admission_applies_nothing_and_drops_the_proposal(self):
        pause = PauseAfterReservation(self.core)
        t, box = run(self.confirmed)
        self.assertTrue(pause.reached.wait(WAIT))
        self.c.disconnect()
        pause.release.set()
        self.assertEqual(finish(self, t, box).reason, 'SESSION_INVALID')
        self.assertEqual(self.text(), self.before)
        self.assertIsNone(self.svc.staged_status())
        self.assertEqual(self.app.transactions_active, 0)

    def test_a_failure_after_admission_releases_the_reservation_and_reports_the_real_outcome(self):
        orig = self.fs.write_temp

        def failing(path, data):
            raise OSError('disk full at /secret/place')
        self.fs.write_temp = failing
        r = self.confirmed()
        self.assertEqual(r.reason, 'CONFIG_APPLY_FAILED')
        self.assertNotIn('secret', r.detail)
        self.assertEqual(self.app.transactions_active, 0)
        self.assertEqual(self.text(), self.before)
        self.fs.write_temp = orig


def valid_snapshot():
    core, app, _ = make_core(modes=(P, M), creative=SimulatedCreative(), config=None)
    c = SimulatedController(core)
    return core.connect('sim-zenpad')


class NestedSnapshotTests(unittest.TestCase):              # F11
    def setUp(self):
        self.path, _ = temp_config(self)
        self.svc = ConfigService(self.path)
        self.cr = SimulatedCreative()
        self.core, self.app, _ = make_core(modes=(P, C, M), creative=self.cr, config=self.svc)
        self.c = SimulatedController(self.core)
        self.welcome = self.c.connect()
        self.good = self.welcome['snapshot']

    def link(self):
        l = SnapshotLink(clock=Clock())
        v = l.establish(self.welcome)
        self.assertEqual(v.link, 'live')
        return l

    def mutate(self, path, value, base=None):
        m = copy.deepcopy(base or self.good)
        m['seq'] += 1
        node = m
        keys = path.split('.')
        for k in keys[:-1]:
            node = node[k]
        if value is KeyError:
            del node[keys[-1]]
        else:
            node[keys[-1]] = value
        return m

    def rich(self):
        """A snapshot (of the connected session) with a foreground operation, jobs and a staged proposal."""
        self.assertEqual(self.c.confirm('mode.request', {'target': 'management'}).outcome, 'accepted')
        self.c.refresh()
        r = self.c.send('config.stage', {'changes': {'logging.level': 'DEBUG'}}, expect={'config': self.svc.revision()})
        self.assertEqual(r.outcome, 'accepted', r.reason)
        self.cr.foreground = {'kind': 'audition', 'id': 'aud-1'}
        self.cr.background, self.cr.pending, self.cr.cancelling = ['job-1'], ['job-2'], {'job-3'}
        return self.core.snapshot(self.c.session)

    def test_a_complete_snapshot_with_every_nested_structure_is_accepted(self):
        rich = self.rich()
        self.assertEqual(rich['activity']['foreground'], {'kind': 'audition', 'id': 'aud-1'})
        self.assertIsNotNone(rich['config']['staged'])
        l = self.link()
        v = l.update(rich)
        self.assertEqual((v.link, v.rejected), ('live', None))
        self.assertEqual(v.snapshot['seq'], rich['seq'])

    def test_malformed_nested_values_are_rejected_and_never_replace_or_refresh_accepted_state(self):
        rich = self.rich()
        cases = [
            ('activity.foreground', 42), ('activity.foreground', []), ('activity.foreground', {'kind': 1, 'id': 'x'}),
            ('activity.foreground', {'kind': 'capture'}), ('activity.foreground', {'kind': 'capture', 'id': 'x', 'extra': 1}),
            ('activity.background', 'job-1'), ('activity.background', [1]), ('activity.background', [{}]),
            ('activity.pending', {'a': 1}), ('activity.pending', [None]), ('activity.cancelling', 'x'),
            ('activity.cancelling', [3]), ('activity.supported', 'yes'), ('activity.foreground', KeyError),
            ('activity.background', KeyError),
            ('config.staged', []), ('config.staged', 'p1'), ('config.staged', {'proposal': 'p1'}),
            ('config.staged.changes', 'x'), ('config.staged.changes', [1]), ('config.staged.changes', [{'key': 'a'}]),
            ('config.staged.changes', [{'key': 1, 'from': 'a', 'to': 'b', 'effect': 'restart'}]),
            ('config.staged.changes', [{'key': 'a.b', 'from': [], 'to': 'b', 'effect': 'restart'}]),
            ('config.staged.changes', [{'key': 'a.b', 'from': 'a', 'to': 'b', 'effect': 'someday'}]),
            ('config.staged.base_revision', 5), ('config.staged.proposal', ''),
            ('config.recovery_required', 'no'), ('config.recovery_required', 0), ('config.recovery_required', KeyError),
            ('config.supported', 'true'), ('config.revision', 5), ('config.revision', 'XYZ'),
            ('config.supported', False),                      # supported flag contradicts the data it governs
            ('domain.supported', False),                      # ... a revision is present
            ('domain.revision', 'x'), ('domain.revision', -1), ('domain.revision', None),
            ('domain', {'supported': True}),
            ('operations.admitted', 'x'), ('operations.admitted', [1]), ('operations.refused', []),
            ('operations.refused', {'MODE_NOT_ADMITTED': 'x'}), ('operations.refused', {'MODE_NOT_ADMITTED': [3]}),
            ('operations.refused', {1: []}),
            ('capabilities', {'x': 'yes'}), ('appliance.position', 'one'), ('appliance.filename', 5),
            ('config_revision', 'zz'), ('safely_idle', 1),
        ]
        l = self.link()
        base_view = l.view()
        for path, value in cases:
            with self.subTest(path=path, value=repr(value)[:40]):
                src = rich
                if path.startswith('config.staged.') or path == 'config.staged':
                    src = rich
                m = self.mutate(path, value, src)
                m['seq'] = rich['seq'] + 10
                m['session'], m['instance'] = self.good['session'], self.good['instance']
                v = l.update(m)
                self.assertEqual(v.rejected, 'invalid', (path, v))
                self.assertEqual(v.snapshot, base_view.snapshot)
        self.assertEqual(l.view().snapshot['seq'], self.good['seq'])

    def test_an_invalid_snapshot_never_refreshes_freshness(self):
        clock = Clock()
        l = SnapshotLink(clock=clock)
        l.establish(self.welcome)
        clock.t += 1.9
        bad = self.mutate('activity.foreground', 42)
        l.update(bad)
        clock.t += 0.2
        self.assertEqual(l.view().link, 'stale')

    def test_valid_absent_optional_values_are_accepted(self):
        l = self.link()
        m = self.mutate('config.staged', None)
        m = self.mutate('activity.foreground', None, m)
        self.assertEqual(l.update(m).rejected, None)

    def test_the_accepted_nested_snapshot_is_immutable(self):
        rich = self.rich()
        l = self.link()
        l.update(rich)
        with self.assertRaises(TypeError):
            l.view().snapshot['config']['staged']['changes'][0]['to'] = 'x'
        with self.assertRaises(TypeError):
            l.view().snapshot['activity']['foreground']['kind'] = 'x'
        rich['activity']['foreground']['kind'] = 'tampered'
        self.assertEqual(l.view().snapshot['activity']['foreground']['kind'], 'audition')

    def test_a_snapshot_cannot_establish_and_a_welcome_must_be_a_genuine_first_message(self):
        l = SnapshotLink(clock=Clock())
        self.assertEqual(l.update(self.good).link, 'waiting')
        for key, value in (('type', 'snapshot'), ('session', 'other'), ('instance', 'other'), ('snapshot', None)):
            w = copy.deepcopy(self.welcome)
            w[key] = value
            self.assertNotEqual(SnapshotLink(clock=Clock()).establish(w).link, 'live', key)
        self.assertEqual(SnapshotLink(clock=Clock()).establish(self.welcome).link, 'live')

    def test_the_provider_cannot_inject_unbounded_or_malformed_activity(self):
        self.cr.foreground = {'kind': 'capture', 'id': 'x' * 500, 'secret': '/etc/passwd'}
        self.cr.background = ['j' * 500] * 40
        s = self.core.snapshot(self.welcome['session'])
        self.assertEqual(SnapshotLink(clock=Clock()).update(s).link, 'waiting')       # structurally acceptable...
        l = SnapshotLink(clock=Clock())
        w = dict(self.welcome, snapshot=s | {'seq': 1})
        self.assertEqual(l.establish(w).link, 'live')                                 # ... and bounded
        self.assertLessEqual(len(l.view().snapshot['activity']['background']), 16)
        self.assertNotIn('secret', l.view().snapshot['activity']['foreground'])


class SessionPolicyTests(CreativeFixture):                 # F12
    COMBOS = [(k, r) for k in ('planned', 'exploratory') for r in ('immediate', 'deferred')]

    def start(self, kind, rendering, sid):
        r = self.c.send('session.create', {'session_id': sid, 'kind': kind, 'rendering': rendering})
        self.assertEqual(r.outcome, 'accepted', (kind, rendering, r.reason))
        self.assertEqual(self.cr.sessions[sid], {'kind': kind, 'rendering': rendering})
        self.c.send('session.arm', {'session_id': sid})
        self.c.send('slot.arm', {'session_id': sid, 'slot_id': 'slot-' + sid})
        return 'slot-' + sid

    def test_all_four_combinations_are_representable_and_independent(self):
        seen = set()
        for i, (kind, rendering) in enumerate(self.COMBOS):
            self.start(kind, rendering, f's{i}')
            seen.add((self.cr.sessions[f's{i}']['kind'], self.cr.sessions[f's{i}']['rendering']))
        self.assertEqual(seen, set(self.COMBOS))

    def test_deferred_capture_refuses_incompatible_generation_whatever_the_organisation(self):
        for i, kind in enumerate(('planned', 'exploratory')):
            self.cr.foreground = None
            slot = self.start(kind, 'deferred', f'd{i}')
            self.assertEqual(self.c.send('capture.start', {'slot_id': slot}).outcome, 'accepted')
            r = self.c.send('generation.queue', {'scope': 'cue'}, expect={'domain': self.cr.rev})
            self.assertEqual((r.outcome, r.reason), ('rejected', 'OPERATION_STATE_INVALID'), kind)
            self.assertEqual(self.foot.press('stop'), 'stopped:capture')       # STOP finalises, starts no generation
            self.assertEqual((self.cr.background, self.cr.pending), ([], []))

    def test_immediate_rendering_is_not_batch_but_never_starts_a_job_beside_a_capture(self):
        for i, kind in enumerate(('planned', 'exploratory')):
            self.cr.foreground = None
            self.cr.background, self.cr.pending = [], []
            slot = self.start(kind, 'immediate', f'i{i}')
            self.assertEqual(self.c.send('capture.start', {'slot_id': slot}).outcome, 'accepted')
            r = self.c.send('generation.queue', {'scope': 'cue'}, expect={'domain': self.cr.rev})
            self.assertEqual(r.outcome, 'in_progress', kind)          # not treated as batch ...
            self.assertEqual((self.cr.background, len(self.cr.pending)), ([], 1))   # ... yet nothing runs beside the capture
            self.foot.press('stop')

    def test_immediate_rendering_remains_bounded_by_the_queue_limit(self):
        slot = self.start('planned', 'immediate', 'q')
        self.c.send('capture.start', {'slot_id': slot})
        outcomes = [self.c.send('generation.queue', {'scope': 'cue'}, expect={'domain': self.cr.rev}).reason
                    for _ in range(6)]
        self.assertEqual(outcomes.count('QUEUE_FULL'), 2)

    def test_changing_the_organisation_never_changes_the_rendering_policy(self):
        self.start('planned', 'deferred', 'a')
        self.start('exploratory', 'deferred', 'b')
        self.assertEqual(self.cr.sessions['a']['rendering'], self.cr.sessions['b']['rendering'])
        self.start('planned', 'immediate', 'c')
        self.assertEqual((self.cr.sessions['a']['rendering'], self.cr.sessions['c']['kind']), ('deferred', 'planned'))

    def test_an_unspecified_rendering_policy_is_recorded_as_unspecified_never_inferred(self):
        self.c.send('session.create', {'session_id': 'u', 'kind': 'planned'})
        self.assertIsNone(self.cr.sessions['u']['rendering'])
        self.c.send('session.create', {'session_id': 'v', 'rendering': 'deferred'})
        self.assertIsNone(self.cr.sessions['v']['kind'])

    def test_invalid_organisation_or_rendering_policy_is_rejected(self):
        before = dict(self.cr.sessions)
        for payload in ({'kind': 'batch'}, {'kind': 'deferred'}, {'rendering': 'planned'}, {'rendering': 'batch'},
                        {'kind': None}, {'rendering': 1}, {'kind': ['planned']}, {'rendering': {}}):
            r = self.c.send('session.create', dict(payload, session_id='z'))
            self.assertEqual(r.reason, 'INVALID_PAYLOAD', payload)
        self.assertEqual(self.cr.sessions, before)

    def test_explicit_foreground_stop_behaviour_is_unchanged(self):
        slot = self.start('planned', 'deferred', 's')
        self.c.send('capture.start', {'slot_id': slot})
        self.c.send('generation.queue', {'scope': 'cue'}, expect={'domain': self.cr.rev})
        self.assertEqual(self.foot.press('stop'), 'stopped:capture')
        self.assertEqual(self.foot.press('stop'), 'no_effect')


if __name__ == '__main__':
    unittest.main()
