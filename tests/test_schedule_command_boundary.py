"""PR #41 final remediation F07-F10: one operator command path, the admitted immutable snapshot and route, structured failure."""
import unittest
from dataclasses import replace
from unittest.mock import patch

from cue.domain.model import DomainError, Termination
from cue.domain.prepared import PreparedCueEngine, SimCue
from cue.schedule import sim
from cue.schedule.devices import DeviceProfile, Purpose, Verification, admit
from cue.schedule.sim import AssetData, AuthoredPreview, Faults, SimulatedPlayback, SimulatedSession
from cue.state import State
from tests.schedrig import DIGEST, PROFILES, TWO_BUS, UNAVAILABLE, domain_assets, make, one_shot, ramp, ready, trace
from tests.test_schedule_lifecycle import F, O, finite_plan, rig, sustained_plan
from tests.test_schedule_remediation import reach, snapshot


class F07CommandBoundaryTests(unittest.TestCase):
    def test_generic_go_with_unavailable_routing_changes_nothing(self):
        pb, eng, box = rig([F, F], [finite_plan('c1'), finite_plan('c2')])
        box['st'] = UNAVAILABLE
        before = snapshot(eng)
        self.assertIsNone(pb.command('go'))
        self.assertEqual(snapshot(eng), before)
        self.assertIsNone(pb.session)

    def test_generic_go_with_invalid_assets_changes_nothing(self):
        pb, eng, _ = rig([F, F], [finite_plan('c1'), finite_plan('c2')])
        pb.data.clear()
        before = snapshot(eng)
        self.assertIsNone(pb.command('go'))
        self.assertEqual(snapshot(eng), before)
        self.assertIsNone(pb.session)

    def test_generic_go_during_active_playback_is_ignored(self):
        pb, eng, _ = rig([F, F], [finite_plan('c1', 10), finite_plan('c2')])
        self.assertEqual(pb.command('go'), 'play')
        session, gen = pb.session, eng.generation
        pb.advance(3)
        self.assertIsNone(pb.command('go'))
        self.assertIs(pb.session, session)
        self.assertEqual((eng.generation, eng.state), (gen, State.PLAYING))

    def test_generic_stop_during_finite_playback_reaches_the_session(self):
        pb, eng, _ = rig([F, F], [finite_plan('c1', 10), finite_plan('c2')])
        pb.command('go')
        pb.advance(3)
        self.assertEqual(pb.command('stop'), 'stop')
        pb.advance(50)
        self.assertEqual((eng.state, eng.index), (State.READY, 0))
        self.assertEqual(pb.session.sched.state, 'settled')

    def test_generic_stop_during_indefinite_playback_releases_the_scheduler(self):
        pb, eng, _ = rig([O, F], [sustained_plan(), finite_plan('c2')])
        pb.command('go')
        pb.advance(5)
        self.assertEqual(pb.command('stop'), 'release')
        pb.advance(5000)
        self.assertEqual((eng.state, eng.index, pb.session.sched.state), (State.READY, 1, 'settled'))

    def test_repeated_generic_stop_during_release_aborts_the_session(self):
        pb, eng, _ = rig([O, F], [sustained_plan(), finite_plan('c2')])
        pb.command('go')
        pb.advance(5)
        pb.command('stop')
        self.assertEqual(pb.command('stop'), 'abort')
        pb.advance(5000)
        self.assertEqual((eng.state, eng.index, pb.session.sched.state), (State.READY, 0, 'aborted'))
        self.assertFalse(eng.termination_unconfirmed)

    def test_commands_coinciding_with_natural_and_release_completion(self):
        pb, eng, _ = rig([F, F], [finite_plan('c1', 10), finite_plan('c2')])
        pb.command('go')
        reach(pb, 10)
        self.assertIsNone(pb.command('stop'))
        self.assertEqual((eng.state, eng.index), (State.READY, 1))
        pb, eng, _ = rig([O, F], [sustained_plan(), finite_plan('c2')])
        pb.command('go')
        reach(pb, 5)
        pb.command('stop')
        end = pb.session.sched.release_deadline
        reach(pb, end)
        self.assertIsNone(pb.command('stop'))
        self.assertEqual((eng.state, eng.index, pb.session.sched.state), (State.READY, 1, 'settled'))

    def test_unsupported_commands_mutate_nothing(self):
        pb, eng, _ = rig([F, F], [finite_plan('c1', 10), finite_plan('c2')])
        for name in ('', 'play', 'GO', 'abort', 'release', 'quit', None, 3, ('go',)):
            before = snapshot(eng)
            self.assertIsNone(pb.command(name), name)
            self.assertEqual(snapshot(eng), before)
            self.assertIsNone(pb.session)

    def test_navigation_after_confirmed_completion(self):
        pb, eng, _ = rig([F, F, F], [finite_plan('c1', 10), finite_plan('c2'), finite_plan('c3')])
        pb.command('go')
        reach(pb, 10)
        pb.command('next')
        self.assertEqual((eng.state, eng.index), (State.READY, 2))
        pb.command('previous')
        pb.command('reset')
        self.assertEqual(eng.index, 0)

    def test_navigation_is_ignored_while_playing(self):
        pb, eng, _ = rig([F, F], [finite_plan('c1', 10), finite_plan('c2')])
        pb.command('go')
        pb.advance(3)
        for n in ('next', 'previous', 'reset'):
            self.assertIsNone(pb.command(n))
        self.assertEqual((eng.state, eng.index), (State.PLAYING, 0))

    def test_no_public_method_commands_the_engine_around_the_boundary(self):
        import inspect
        src = inspect.getsource(SimulatedPlayback)
        calls = [l.strip() for l in src.splitlines() if "engine.command(" in l]
        self.assertEqual(sorted(calls), sorted([
            "if self.engine.command('go') != 'play':", "intent = self.engine.command('stop')", "return self.engine.command(name)"]))


class F08SnapshotTests(unittest.TestCase):
    def test_clearing_the_mapping_immediately_after_gos_commit_cannot_affect_execution(self):
        pb, eng, _ = rig([F, F], [finite_plan('c1', 10), finite_plan('c2')])
        orig = eng.command

        def wrapped(n):
            r = orig(n)
            if n == 'go':
                pb.data.clear()
            return r
        eng.command = wrapped
        r = pb.go()
        self.assertTrue(r.started)
        self.assertEqual(eng.state, State.PLAYING)
        self.assertIsNotNone(pb.session)
        pb.advance(20)
        self.assertEqual((eng.state, eng.index), (State.READY, 1))

    def test_replacement_and_mutation_after_admission_render_exactly_the_admitted_snapshot(self):
        left = [0.01 * (i + 1) for i in range(10)]
        plan, _ = make([one_shot('l1', 10, bus='A', aid='a1')], data={'a1': sim.AssetData(left, left, DIGEST)}, cue_id='c1')
        data = {'a1': sim.AssetData(left, left, DIGEST)}
        pb, eng, _ = rig([F], [(plan, data)])
        want = None
        ref, _, _ = rig([F], [(plan, {'a1': sim.AssetData(list(left), list(left), DIGEST)})])
        ref.go()
        want = ref.session.backend.render(0, 10)
        pb.go()
        left[3] = 99.0
        pb.data['a1'] = AssetData((9.0,) * 10, (9.0,) * 10, DIGEST)
        pb.data.pop('a1')
        self.assertEqual(pb.session.backend.render(0, 10), want)

    def test_a_mapping_whose_lookups_differ_cannot_substitute_material(self):
        plan, d = finite_plan('c1')

        class Flaky(dict):
            calls = 0

            def get(self, k, default=None):
                Flaky.calls += 1
                return dict.get(self, k, default) if Flaky.calls == 1 else None

            def __getitem__(self, k):
                raise AssertionError('execution re-read the caller mapping')
        pb, eng, _ = rig([F, F], [(plan, d), finite_plan('c2')])
        pb.data = Flaky(d)
        self.assertTrue(pb.go().started)
        pb.advance(30)
        self.assertEqual(eng.index, 1)

    def test_preview_executes_the_admitted_snapshot_too(self):
        plan, d = finite_plan('c1')

        class Flaky(dict):
            n = 0

            def get(self, k, default=None):
                Flaky.n += 1
                return dict.get(self, k, default) if Flaky.n == 1 else None
        pv = AuthoredPreview(plan, Flaky(d), TWO_BUS, ready('card4'), domain_assets(plan))
        adm = pv.play()
        self.assertTrue(adm.ok)
        self.assertIsNotNone(pv.session)
        ref, _, _ = rig([F], [finite_plan('c1')])
        ref.go()
        self.assertEqual(pv.session.backend.render(0, 10), ref.session.backend.render(0, 10))

    def test_failure_during_session_preparation_commits_nothing(self):
        pb, eng, _ = rig([F, F], [finite_plan('c1'), finite_plan('c2')])
        real = sim.SimulatedSession

        class Boom:
            def __init__(self, *a, **k):
                raise DomainError([])
        sim.SimulatedSession = Boom
        try:
            before = snapshot(eng)
            r = pb.go()
        finally:
            sim.SimulatedSession = real
        self.assertFalse(r.started)
        self.assertEqual(snapshot(eng), before)
        self.assertIsNone(pb.session)
        self.assertTrue(pb.go().started)                      # and a deliberate GO afterwards still works

    def test_failure_after_the_commit_is_a_controlled_lifecycle_failure(self):
        pb, eng, _ = rig([F, F], [finite_plan('c1'), finite_plan('c2')])
        pb._deliver = lambda *a: (_ for _ in ()).throw(RuntimeError('boom'))
        self.assertTrue(pb.go().started)
        del pb._deliver
        self.assertEqual(eng.state, State.ERROR)
        self.assertTrue(pb.session.sched.terminal)
        self.assertTrue(eng.termination_unconfirmed)          # nothing is presumed silent
        self.assertIsNone(pb.command('go'))

    def test_standalone_session_still_validates_its_own_material(self):
        plan, d = finite_plan('c1')
        with self.assertRaises(DomainError):
            SimulatedSession(plan, {}, TWO_BUS.bus_map)
        with self.assertRaises(DomainError):
            SimulatedSession(plan, d, TWO_BUS.bus_map, bound='not a snapshot')
        self.assertTrue(SimulatedSession(plan, d, TWO_BUS.bus_map).active)


class F09RouteTests(unittest.TestCase):
    def profile(self, pair):
        return DeviceProfile('card4', (48000,), 4, (('A', pair), ('B', (3, 4))), Verification.SIMULATED)

    def test_a_profile_with_a_mutable_pair_is_refused_not_trusted(self):
        plan, d = finite_plan('c1')
        pair = [1, 2]
        adm = admit(plan, ready('card4'), {'card4': self.profile(pair)}, Purpose.SIMULATION)
        self.assertEqual(adm.codes, ('PROFILE_INVALID',))
        pb, eng, _ = rig([F], [(plan, d)])
        pb.profiles = {'card4': self.profile(pair)}
        self.assertFalse(pb.go().started)
        self.assertEqual(eng.state, State.READY)

    def test_malformed_nested_structures(self):
        plan, _ = finite_plan('c1')
        for bus_map in ((('A', [1, 2]),), (['A', (1, 2)],), (('A', (1, 2, 3)),), (('A', (1,)),), (('A', 'ab'),), ((1, (1, 2)),),
                        (('A', (1.0, 2)),), (('A', (True, 2)),), ((('A',), (1, 2)),), ('AB',), None):
            p = DeviceProfile('card4', (48000,), 4, bus_map, Verification.SIMULATED)
            self.assertFalse(admit(plan, ready('card4'), {'card4': p}, Purpose.SIMULATION).ok, bus_map)

    def test_duplicate_physical_channels_are_refused(self):
        plan, _ = finite_plan('c1')
        for bus_map in ((('A', (1, 2)), ('B', (2, 3))), (('A', (1, 1)),), (('A', (1, 2)), ('A', (3, 4)))):
            p = DeviceProfile('card4', (48000,), 4, bus_map, Verification.SIMULATED)
            self.assertIn('MAPPING_CONFLICT', admit(plan, ready('card4'), {'card4': p}, Purpose.SIMULATION).codes)

    def test_the_admitted_route_is_canonical_and_immutable_and_is_what_executes(self):
        plan, d = make([one_shot('l1', 10, bus='A', aid='a1'), one_shot('l2', 10, bus='B', aid='a2')], cue_id='c1')
        profiles = {'card4': self.profile((1, 2))}
        pb, eng, _ = rig([F], [(plan, d)])
        pb.profiles = profiles
        self.assertTrue(pb.go().started)
        route = pb.last_admission.route
        self.assertEqual(route, (('A', (1, 2)), ('B', (3, 4))))
        self.assertTrue(all(isinstance(x, tuple) for _, x in route))
        profiles['card4'] = self.profile((3, 4))                   # replace the caller's mapping entry
        profiles.clear()
        self.assertEqual(pb.session.backend.channel_map, {'A': (1, 2), 'B': (3, 4)})

    def test_independent_simultaneous_a_and_b_rendering_after_admission(self):
        plan, d = make([one_shot('l1', 10, bus='A', aid='a1'), one_shot('l2', 10, bus='B', aid='a2')],
                       data={'a1': ramp(10, 0.01), 'a2': ramp(10, 0.02, -1)}, cue_id='c1')
        pb, eng, _ = rig([F], [(plan, d)])
        pb.go()
        out = pb.session.backend.render(0, 10)
        self.assertEqual(sorted(out), [1, 2, 3, 4])
        self.assertGreater(max(out[1]), 0)
        self.assertGreater(max(out[3]), 0)
        self.assertLess(min(out[4]), 0)
        self.assertNotEqual(out[1], out[3])

    def test_preview_routing_is_immutable_too(self):
        plan, d = finite_plan('c1')
        pv = AuthoredPreview(plan, d, self.profile((1, 2)), ready('card4'), domain_assets(plan))
        self.assertTrue(pv.play().ok)
        self.assertEqual(pv.session.backend.channel_map, {'A': (1, 2), 'B': (3, 4)})
        self.assertEqual(AuthoredPreview(plan, d, self.profile([1, 2]), ready('card4'), domain_assets(plan)).play().codes, ('PROFILE_INVALID',))

    def test_identity_verification_and_no_fallback_are_preserved(self):
        plan, _ = finite_plan('c1')
        self.assertEqual(admit(plan, ready('card1'), {'card1': self.profile((1, 2))}, Purpose.SIMULATION).codes, ('PROFILE_IDENTITY_MISMATCH',))
        self.assertEqual(admit(plan, ready('card4'), {'card4': replace(self.profile((1, 2)), verification=Verification.UNVERIFIED)},
                               Purpose.SIMULATION).codes, ('MAPPING_UNVERIFIED',))


class F10StructuredFailureTests(unittest.TestCase):
    TEXTS = ('decoder aborted unexpectedly', 'abort', 'aborted', 'stop requested', 'abort failed: stop', 'x', '', 'ABORT')

    def run_failure(self, text, stop_all_fails):
        pb, eng, _ = rig([O, F], [sustained_plan(), finite_plan('c2')], faults=Faults(stop_all_fails=stop_all_fails))
        pb.go()
        pb.advance(5)
        pb._deliver(pb.session.fail(text), pb.session.generation)
        return pb, eng

    def test_failed_termination_is_unconfirmed_whatever_the_wording(self):
        for text in self.TEXTS:
            pb, eng = self.run_failure(text, True)
            self.assertEqual(eng.state, State.ERROR, text)
            self.assertTrue(eng.termination_unconfirmed, text)
            self.assertFalse(pb.silence_confirmed, text)
            self.assertFalse(eng.safe_to_replace, text)
            self.assertIsNone(pb.command('go'), text)
            self.assertIsNone(pb.command('stop'), text)
            self.assertEqual(eng.state, State.ERROR, text)

    def test_confirmed_termination_is_acknowledged_by_stop_whatever_the_wording(self):
        for text in self.TEXTS:
            pb, eng = self.run_failure(text, False)
            self.assertFalse(eng.termination_unconfirmed, text)
            pb.command('stop')
            self.assertEqual(eng.state, State.READY, text)

    def test_failure_text_is_kept_for_diagnostics(self):
        pb, eng = self.run_failure('decoder aborted unexpectedly', True)
        self.assertEqual(eng.error, 'decoder aborted unexpectedly')
        failed = [e for e in pb.log if e.kind == 'cue_failed'][0]
        self.assertEqual((failed.detail, failed.cause), ('decoder aborted unexpectedly', 'failure'))

    def test_abort_timeout_is_distinguishable_and_unconfirmed(self):
        pb, eng, _ = rig([O, F], [sustained_plan(), finite_plan('c2')], faults=Faults(abort_ack_delay=None))
        pb.go()
        pb.advance(5)
        pb.stop()
        pb.stop()
        pb.advance(pb.session.plan.abort_bound_frames + 2)
        failed = [e for e in pb.log if e.kind == 'cue_failed'][0]
        self.assertEqual(failed.cause, 'abort_timeout')
        self.assertTrue(eng.termination_unconfirmed)

    def test_failure_during_abort_stays_unconfirmed_and_only_valid_acknowledgement_clears(self):
        for text in ('plain', 'abort'):
            pb, eng, _ = rig([O, F], [sustained_plan(), finite_plan('c2')], faults=Faults(abort_ack_delay=None))
            pb.go()
            pb.advance(5)
            pb.stop()
            pb.stop()
            pb._deliver(pb.session.fail(text), pb.session.generation)
            self.assertTrue(eng.termination_unconfirmed, text)
            gen = eng.generation
            before = snapshot(eng)
            self.assertFalse(pb.inject_late(gen - 1, 'aborted'))
            self.assertFalse(pb.inject_late(gen, 'stopped'))
            self.assertEqual(snapshot(eng), before)

    def test_late_acknowledgement_clears_exactly_once_then_deliberate_go(self):
        pb, eng = self.run_failure('decoder aborted unexpectedly', True)
        self.assertFalse(pb.late_silence_ack(eng.generation + 1))
        self.assertTrue(pb.late_silence_ack())
        self.assertFalse(pb.late_silence_ack())
        pb.command('stop')
        self.assertEqual(eng.state, State.READY)
        pb.faults.stop_all_fails = False
        self.assertEqual(pb.command('go'), 'play')

    def test_no_lifecycle_decision_parses_message_text(self):
        import inspect
        for fn in (sim.SimulatedSession._after, sim.SimulatedPlayback._deliver):
            self.assertNotIn('detail or', inspect.getsource(fn))
            self.assertNotIn("'abort' in", inspect.getsource(fn))


class F11StartupRecoveryTests(unittest.TestCase):
    def delivery_failure(self):
        pb, eng, _ = rig([F, F], [finite_plan('c1'), finite_plan('c2')])
        with patch.object(pb, '_deliver', side_effect=RuntimeError('startup delivery failure')):
            self.assertTrue(pb.go().started)
        return pb, eng

    def test_engine_and_session_agree_that_silence_is_owed(self):
        pb, eng = self.delivery_failure()
        self.assertEqual(eng.state, State.ERROR)
        self.assertTrue(eng.termination_unconfirmed)
        self.assertTrue(pb.session.unconfirmed)
        self.assertEqual(pb.session.sched.state, 'failed')
        self.assertFalse(pb.silence_confirmed)
        self.assertIn('startup delivery failure', eng.error)          # the original failure stays in the diagnostics

    def test_recovery_after_valid_confirmation_then_explicit_acknowledgement_and_deliberate_go(self):
        pb, eng = self.delivery_failure()
        self.assertTrue(pb.late_silence_ack(eng.generation))
        self.assertFalse(pb.session.unconfirmed)
        self.assertFalse(eng.termination_unconfirmed)
        self.assertEqual(eng.state, State.ERROR)                      # confirmed silence is not an acknowledged error
        self.assertEqual(pb.go().reason, 'ignored: ERROR')            # nothing restarts by itself
        pb.command('stop')                                            # the explicit error acknowledgement
        self.assertEqual((eng.state, eng.index), (State.READY, 0))
        self.assertTrue(pb.go().started)
        self.assertEqual(eng.state, State.PLAYING)

    def test_everything_stays_prohibited_while_silence_is_genuinely_unconfirmed(self):
        pb, eng = self.delivery_failure()
        before = snapshot(eng)
        self.assertIsNone(pb.command('go'))
        for n in ('next', 'previous', 'reset', 'stop'):
            self.assertIsNone(pb.command(n))
        self.assertFalse(eng.load(eng.cues))
        self.assertFalse(eng.safe_to_replace)
        self.assertEqual(snapshot(eng), before)

    def test_wrong_generation_and_duplicate_confirmations_change_nothing(self):
        pb, eng = self.delivery_failure()
        before = snapshot(eng)
        for g in (eng.generation - 1, eng.generation + 1, 0, -1):
            self.assertFalse(pb.late_silence_ack(g))
        self.assertFalse(pb.inject_late(eng.generation, 'stopped'))
        self.assertEqual(snapshot(eng), before)
        self.assertTrue(pb.session.unconfirmed)
        self.assertTrue(pb.late_silence_ack(eng.generation))
        after = snapshot(eng)
        self.assertFalse(pb.late_silence_ack(eng.generation))         # duplicate
        self.assertEqual(snapshot(eng), after)

    def test_a_persistent_advance_failure_cannot_escape_or_leave_the_engine_playing(self):
        pb, eng, _ = rig([F], [finite_plan('c1')])
        with patch.object(SimulatedSession, 'advance', side_effect=RuntimeError('backend advance failed')):
            r = pb.go()
        self.assertTrue(r.started)
        self.assertEqual(eng.state, State.ERROR)
        self.assertTrue(eng.termination_unconfirmed)
        self.assertTrue(pb.session.unconfirmed)
        self.assertTrue(pb.session.sched.terminal)
        self.assertIn('backend advance failed', eng.error)
        self.assertIsNone(pb.command('go'))
        self.assertTrue(pb.late_silence_ack(eng.generation))          # the same recovery mechanism, never manufactured
        pb.command('stop')
        self.assertEqual(eng.state, State.READY)
        self.assertTrue(pb.go().started)

    def test_silence_is_never_manufactured_by_the_failure_path(self):
        pb, eng = self.delivery_failure()
        for _ in range(3):
            pb.advance(1000)
            pb.audio_changed()
        self.assertTrue(eng.termination_unconfirmed)
        self.assertTrue(pb.session.unconfirmed)

    def test_preparation_failure_before_the_commit_leaves_everything_unchanged(self):
        pb, eng, _ = rig([F, F], [finite_plan('c1', 10), finite_plan('c2')])
        pb.go()
        pb.advance(20)                                                # cue 1 completed; cue 2 armed
        old, before = pb.session, snapshot(eng)
        for exc in (DomainError([]), RuntimeError('boom'), KeyError('x')):
            with patch.object(sim, 'SimulatedSession', side_effect=exc):
                r = pb.go()
            self.assertFalse(r.started)
            self.assertIn('EXECUTION_PREPARATION_FAILED', r.admission.codes)
            self.assertEqual(snapshot(eng), before)
            self.assertIs(pb.session, old)
        self.assertTrue(pb.go().started)

    def test_preview_never_reports_success_when_execution_fails(self):
        plan, d = finite_plan('c1')
        with patch.object(sim, 'SimulatedSession', side_effect=RuntimeError('boom')):
            pv = AuthoredPreview(plan, d, TWO_BUS, ready('card4'), domain_assets(plan))
            adm = pv.play()
        self.assertFalse(adm.ok)
        self.assertEqual(adm.codes, ('EXECUTION_PREPARATION_FAILED',))
        self.assertIsNone(pv.session)
        self.assertIs(pv.admission, adm)
        with patch.object(SimulatedSession, 'advance', side_effect=RuntimeError('boom')):
            pv = AuthoredPreview(plan, d, TWO_BUS, ready('card4'), domain_assets(plan))
            adm = pv.play()
        self.assertFalse(adm.ok)
        self.assertIsNone(pv.session)
        self.assertEqual(pv.log, [])


if __name__ == '__main__':
    unittest.main()
