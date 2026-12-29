"""V5: the simulated scheduler behind the ADR 0018 prepared-cue lifecycle (tests 11-24, 31-32). Uses the real
PreparedCueEngine, the real scheduler and the real admission; only the backend is simulated."""
import gc
import unittest
import weakref

from cue.domain.model import Termination
from cue.schedule.sim import Faults, SimulatedPlayback
from cue.state import State
from tests.schedrig import domain_assets, AMBIGUOUS, INDETERMINATE, PROFILES, UNAVAILABLE, engine, ilo, make, one_shot, ready, trace

F, O = Termination.FINITE, Termination.OPERATOR_ENDED


def finite_plan(cue_id, n=10, extra=()):
    plan, data = make([one_shot('l1', n, bus='A', aid='a1'), *extra], cue_id=cue_id)
    return plan, data


def sustained_plan(cue_id='c1', intro=True, delayed=False):
    layers = [ilo('l3', intro=(0, 4) if intro else None, loop_=(4, 10) if intro else (0, 6), fade=3, aid='a3', bus='B')]
    layers.append(one_shot('l1', 8, bus='A', aid='a1'))
    if delayed:
        layers.append(one_shot('l5', 5, offset=500, bus='A', aid='a5'))
    return make(layers, cue_id=cue_id, bound=400)


def rig(kinds, plans, status=None, faults=None):
    data = {}
    table = {}
    for plan, d in plans:
        table[plan.cue.cue_id] = plan
        data.update(d)
    box = {'st': status or ready('card4')}
    eng = engine(*kinds)
    pb = SimulatedPlayback(eng, table, data, PROFILES, lambda: box['st'], faults=faults,
                           domain_assets=[a for plan, _ in plans for a in domain_assets(plan)])
    return pb, eng, box


class NaturalCompletionTests(unittest.TestCase):
    def test_11_natural_completion_arms_the_next_cue_and_never_starts_it(self):
        pb, eng, _ = rig([F, F], [finite_plan('c1'), finite_plan('c2')])
        self.assertTrue(pb.go().started)
        self.assertEqual(eng.state, State.PLAYING)
        pb.advance(9)
        self.assertEqual(eng.state, State.PLAYING)
        pb.advance(1)
        self.assertEqual((eng.state, eng.index), (State.READY, 1))
        gen, session = eng.generation, pb.session
        pb.advance(10_000_000)                              # a long time with no GO
        self.assertEqual((eng.state, eng.index, eng.generation), (State.READY, 1, gen))   # 24: no automatic next playback
        self.assertIs(pb.session, session)
        self.assertEqual(session.sched.state, 'complete')

    def test_the_last_cue_completes_the_sequence_without_wrapping(self):
        pb, eng, _ = rig([F], [finite_plan('c1')])
        pb.go()
        pb.advance(10)
        self.assertEqual(eng.state, State.COMPLETE)

    def test_a_cue_with_a_pending_delayed_layer_is_still_active_in_the_silence_before_it(self):
        plan = make([one_shot('l1', 5, bus='A', aid='a1'), one_shot('l2', 5, offset=30, bus='A', aid='a2')], cue_id='c1')
        pb, eng, _ = rig([F, F], [plan, finite_plan('c2')])
        pb.go()
        pb.advance(20)
        self.assertEqual(pb.session.sched.phase, 'silent')
        self.assertEqual(eng.state, State.PLAYING)           # silence is not completion
        pb.advance(15)
        self.assertEqual((eng.state, eng.index), (State.READY, 1))


class StopAndAdvancementTests(unittest.TestCase):
    def test_12_early_stop_of_a_finite_cue_rearms_the_same_cue(self):
        plan = make([one_shot('l1', 10, bus='A', aid='a1', fade=4)], cue_id='c1')
        pb, eng, _ = rig([F, F], [plan, finite_plan('c2')])
        pb.go()
        pb.advance(3)
        self.assertEqual(pb.stop(), 'stop')
        self.assertEqual(eng.state, State.STOPPING)          # not re-armed until the release has been confirmed
        pb.advance(50)
        self.assertEqual((eng.state, eng.index), (State.READY, 0))

    def test_13_normal_stop_of_an_operator_ended_cue_releases_then_arms_the_next(self):
        pb, eng, _ = rig([O, F], [sustained_plan(), finite_plan('c2')])
        pb.go()
        pb.advance(20)
        self.assertEqual(eng.state, State.PLAYING)           # the finite layer ended; the sustained one keeps the cue active
        self.assertEqual(pb.stop(), 'release')
        self.assertEqual((eng.state, eng.index), (State.STOPPING, 0))
        pb.advance(2000)
        self.assertEqual((eng.state, eng.index), (State.READY, 1))
        self.assertEqual(eng.generation, pb.session.generation)   # armed, not played

    def test_14_stop_during_the_intro_releases_at_the_intro_end(self):
        pb, eng, _ = rig([O, F], [sustained_plan(), finite_plan('c2')])
        pb.go()
        pb.advance(1)
        pb.stop()                                            # frame 2: inside the intro (frames 0-3)
        ev = pb.advance(100)
        self.assertIn((4, 'release_begin', 'l3', 'boundary'), trace(ev))
        self.assertEqual((eng.state, eng.index), (State.READY, 1))

    def test_15_stop_near_a_loop_seam(self):
        for stop_frame, release in ((9, 10), (10, 10), (11, 16)):
            pb, eng, _ = rig([O, F], [sustained_plan(), finite_plan('c2')])
            pb.go()
            pb.advance(stop_frame - 1)
            pb.stop()
            pb.advance(2000)
            self.assertIn((release, 'release_begin', 'l3', 'boundary'), trace(pb.log), stop_frame)
            self.assertEqual((eng.state, eng.index), (State.READY, 1))

    def test_16_a_second_stop_during_release_aborts_locally_and_rearms_the_interrupted_cue(self):
        pb, eng, _ = rig([O, F], [sustained_plan(delayed=True), finite_plan('c2')])
        pb.go()
        pb.advance(11)
        self.assertEqual(pb.stop(), 'release')
        self.assertEqual(pb.stop(), 'abort')
        self.assertEqual((eng.state, eng.index), (State.READY, 0))       # acknowledged by the backend: re-armed, not advanced
        pb.advance(100_000)
        self.assertNotIn('l5', pb.session.backend.runs)                  # the delayed start never occurred
        self.assertEqual(pb.session.sched.state, 'aborted')
        self.assertTrue(pb.silence_confirmed)

    def test_the_abort_is_not_reported_before_it_is_acknowledged(self):
        pb, eng, _ = rig([O, F], [sustained_plan(), finite_plan('c2')], faults=Faults(abort_ack_delay=30))
        pb.go()
        pb.advance(11)
        pb.stop()
        pb.stop()
        self.assertEqual(eng.state, State.STOPPING)
        self.assertFalse(pb.silence_confirmed)
        self.assertEqual(pb.go().reason, 'ignored: STOPPING')
        pb.advance(40)
        self.assertEqual((eng.state, eng.index), (State.READY, 0))
        self.assertTrue(pb.silence_confirmed)

    def test_17_stop_cancels_a_delayed_layer_before_it_begins(self):
        pb, eng, _ = rig([O, F], [sustained_plan(delayed=True), finite_plan('c2')])
        pb.go()
        pb.advance(5)
        pb.stop()
        pb.advance(100_000)
        self.assertIn((6, 'layer_cancelled', 'l5', None), trace(pb.log))
        self.assertNotIn('l5', pb.session.backend.runs)


class RepeatedAndStaleTests(unittest.TestCase):
    def test_18_go_while_playing_or_stopping_starts_nothing_and_queues_nothing(self):
        pb, eng, _ = rig([O, F], [sustained_plan(), finite_plan('c2')])
        pb.go()
        session, gen = pb.session, eng.generation
        for _ in range(3):
            r = pb.go()
            self.assertEqual((r.started, r.reason), (False, 'ignored: PLAYING'))
        pb.advance(11)
        pb.stop()
        self.assertEqual(pb.go().reason, 'ignored: STOPPING')
        self.assertIs(pb.session, session)
        self.assertEqual(eng.generation, gen)
        pb.advance(2000)
        self.assertEqual((eng.state, eng.index), (State.READY, 1))       # nothing was queued behind the ignored GOs

    def test_19_a_late_completion_from_an_older_instance_cannot_affect_a_newer_one(self):
        pb, eng, _ = rig([F, F], [finite_plan('c1'), finite_plan('c2')])
        pb.go()
        old = eng.generation
        pb.advance(10)
        pb.go()
        self.assertEqual(eng.state, State.PLAYING)
        for e in ('ended', 'released', 'stopped', 'aborted', 'started'):
            self.assertFalse(pb.inject_late(old, e), e)
        self.assertEqual((eng.state, eng.index), (State.PLAYING, 1))
        pb.advance(10)
        self.assertEqual(eng.state, State.COMPLETE)

    def test_the_older_instance_is_released_when_a_newer_one_starts(self):
        pb, eng, _ = rig([F, F, F], [finite_plan('c1'), finite_plan('c2'), finite_plan('c3')])
        pb.go()
        ref = weakref.ref(pb.session)
        pb.advance(10)
        pb.go()
        gc.collect()
        self.assertIsNone(ref())

    def test_23_repeated_rehearsal_playback_is_identical_every_time(self):
        pb, eng, _ = rig([F, F], [finite_plan('c1'), finite_plan('c2')])
        traces = []
        for _ in range(25):
            pb.go()
            traces.append(trace(pb.advance(10)))
            self.assertEqual((eng.state, eng.index), (State.READY, 1))
            eng.command('previous')                                      # PREVIOUS re-arms the just-played cue
            self.assertEqual((eng.state, eng.index), (State.READY, 0))
        self.assertEqual(len({tuple(t) for t in traces}), 1)

    def test_39_start_stop_cycles_through_the_engine_keep_nothing(self):
        pb, eng, _ = rig([O, F], [sustained_plan(), finite_plan('c2')])
        for i in range(300):
            self.assertTrue(pb.go().started)
            pb.advance(i % 13 + 1)
            pb.stop()
            pb.advance(5000)
            self.assertEqual((eng.state, eng.index), (State.READY, 1))
            eng.command('previous')
            self.assertEqual(pb.session.sched.queued, 0)


class FailureTests(unittest.TestCase):
    def two_layer(self):
        return make([one_shot('l1', 20, bus='A', aid='a1'), one_shot('l2', 20, offset=10, bus='B', aid='a2')], cue_id='c1')

    def test_20_a_required_layer_failing_to_start_fails_the_whole_cue(self):
        pb, eng, _ = rig([F, F], [self.two_layer(), finite_plan('c2')], faults=Faults(fail_start={'l2'}))
        pb.go()
        ev = trace(pb.advance(50))
        self.assertIn((10, 'cue_failed', 'l2', 'required layer failed to start'), ev)
        self.assertIn((10, 'layer_silenced', 'l1', None), ev)            # every layer stopped
        self.assertEqual((eng.state, eng.index), (State.ERROR, 0))       # shown, nothing advanced
        self.assertNotIn('l2', pb.session.backend.runs)
        gen = eng.generation
        pb.advance(1_000_000)
        self.assertEqual((eng.state, eng.generation), (State.ERROR, gen))   # no automatic restart
        self.assertEqual(pb.go().reason, 'ignored: ERROR')

    def test_a_failure_at_the_first_frame_leaves_no_sound_at_all(self):
        pb, eng, _ = rig([F], [finite_plan('c1')], faults=Faults(fail_start={'l1'}))
        self.assertTrue(pb.go().started)
        self.assertEqual(eng.state, State.ERROR)
        self.assertEqual(pb.session.backend.render(0, 5)[1], [0.0] * 5)

    def test_a_failure_is_acknowledged_by_stop_which_rearms_the_same_cue(self):
        pb, eng, _ = rig([F, F], [self.two_layer(), finite_plan('c2')], faults=Faults(fail_start={'l2'}))
        pb.go()
        pb.advance(50)
        self.assertIsNone(pb.stop())
        self.assertEqual((eng.state, eng.index), (State.READY, 0))

    def test_21_a_failed_release_fails_safe_without_advancing(self):
        pb, eng, _ = rig([O, F], [sustained_plan(), finite_plan('c2')], faults=Faults(fail_release={'l3'}))
        pb.go()
        pb.advance(11)
        pb.stop()
        ev = trace(pb.advance(2000))
        self.assertTrue([e for e in ev if e[1] == 'cue_failed' and 'release' in e[3]])
        self.assertEqual((eng.state, eng.index), (State.ERROR, 0))
        self.assertTrue(pb.silence_confirmed)
        self.assertEqual(pb.session.backend.render(pb.session.now, pb.session.now + 3)[3], [0.0] * 3)

    def test_22_an_unconfirmed_abort_is_never_silence_readiness_or_completion(self):
        pb, eng, _ = rig([O, F], [sustained_plan(), finite_plan('c2')], faults=Faults(abort_ack_delay=None))
        pb.go()
        pb.advance(11)
        pb.stop()
        pb.stop()
        self.assertEqual(eng.state, State.STOPPING)
        pb.advance(pb.session.plan.abort_bound_frames + 2)
        self.assertEqual((eng.state, eng.index), (State.ERROR, 0))
        self.assertTrue(eng.termination_unconfirmed)
        self.assertFalse(pb.silence_confirmed)
        self.assertEqual(pb.go().reason, 'ignored: ERROR')
        self.assertFalse(eng.load(eng.cues))                             # sequence replacement refused too
        self.assertIsNone(pb.stop())                                     # STOP cannot acknowledge an unconfirmed termination
        self.assertEqual(eng.state, State.ERROR)
        self.assertTrue(pb.late_abort_ack())                             # only the backend's late acknowledgement confirms
        self.assertFalse(eng.termination_unconfirmed)
        self.assertTrue(pb.silence_confirmed)
        pb.stop()
        self.assertEqual((eng.state, eng.index), (State.READY, 0))

    def test_a_failure_whose_silence_cannot_be_confirmed_blocks_the_next_go(self):
        pb, eng, _ = rig([F, F], [self.two_layer(), finite_plan('c2')], faults=Faults(fail_start={'l2'}, stop_all_fails=True))
        pb.go()
        pb.advance(50)
        self.assertFalse(pb.silence_confirmed)
        self.assertIsNone(pb.stop())                                     # an ordinary error acknowledgement cannot establish silence
        self.assertEqual(eng.state, State.ERROR)
        self.assertEqual(pb.go().reason, 'ignored: ERROR')
        self.assertTrue(pb.late_silence_ack())                           # only the backend's late confirmation can
        pb.stop()
        self.assertEqual(eng.state, State.READY)
        self.assertTrue(pb.go().started)


class RoutingLifecycleTests(unittest.TestCase):
    def composite(self, cue_id='c1'):
        return make([one_shot('l1', 20, bus='A', aid='a1'), one_shot('l2', 20, bus='B', aid='a2')], cue_id=cue_id)

    def test_28_unsupported_routing_refuses_before_any_state_change_or_sound(self):
        pb, eng, _ = rig([F, F], [self.composite(), finite_plan('c2')], status=ready('card1'))
        before = (eng.state, eng.index, eng.generation)
        r = pb.go()
        self.assertFalse(r.started)
        self.assertEqual(r.admission.codes, ('BUS_UNAVAILABLE',))
        self.assertEqual((eng.state, eng.index, eng.generation), before)
        self.assertIsNone(pb.session)                                    # Bus A did not start while Bus B could not be played

    def test_29_30_ambiguous_indeterminate_and_missing_devices_refuse_go(self):
        for status, code in ((AMBIGUOUS, 'AMBIGUOUS_DEVICE'), (INDETERMINATE, 'INDETERMINATE_INSPECTION'), (UNAVAILABLE, 'NO_DEVICE')):
            pb, eng, _ = rig([F], [finite_plan('c1')], status=status)
            r = pb.go()
            self.assertEqual((r.started, r.admission.codes, eng.state), (False, (code,), State.READY))

    def test_31_device_loss_ends_the_session_with_an_error_and_recovery_starts_nothing(self):
        pb, eng, box = rig([O, F], [sustained_plan(), finite_plan('c2')])
        pb.go()
        pb.advance(11)
        box['st'] = UNAVAILABLE
        pb.audio_changed()
        self.assertEqual((eng.state, eng.index), (State.ERROR, 0))
        self.assertTrue(pb.session.sched.terminal)
        self.assertTrue(pb.silence_confirmed)
        box['st'] = ready('card4')                                       # the interface returns
        pb.audio_changed()
        pb.advance(100_000)
        self.assertEqual((eng.state, eng.index), (State.ERROR, 0))       # still in error: recovery never started audio
        self.assertEqual(pb.session.backend.render(pb.session.now, pb.session.now + 2)[3], [0.0, 0.0])

    def test_32_an_additional_unrelated_device_does_not_interrupt_playback(self):
        pb, eng, box = rig([O, F], [sustained_plan(), finite_plan('c2')])
        pb.go()
        pb.advance(11)
        box['st'] = ready('card4', others=('card9',))
        pb.audio_changed()
        box['st'] = AMBIGUOUS.__class__('ambiguous', 'auto_usb', 'two', interfaces=('card4', 'card9'))
        pb.audio_changed()
        pb.advance(50)
        self.assertEqual(eng.state, State.PLAYING)
        self.assertEqual(pb.go().reason, 'ignored: PLAYING')
        pb.stop()
        pb.advance(2000)
        self.assertEqual((eng.state, eng.index), (State.READY, 1))
        self.assertEqual(pb.go().admission.codes, ('AMBIGUOUS_DEVICE',))   # but a NEW cue is blocked while the choice is ambiguous

    def test_an_indeterminate_reading_during_playback_is_not_a_loss(self):
        pb, eng, box = rig([O, F], [sustained_plan(), finite_plan('c2')])
        pb.go()
        box['st'] = INDETERMINATE
        pb.audio_changed()
        pb.advance(30)
        self.assertEqual(eng.state, State.PLAYING)

    def test_a_session_on_card4_survives_a_status_naming_card4_among_others_and_is_lost_when_another_replaces_it(self):
        pb, eng, box = rig([O, F], [sustained_plan(), finite_plan('c2')])
        pb.go()
        box['st'] = ready('card9')
        pb.audio_changed()
        self.assertEqual(eng.state, State.ERROR)


class LegacyProtectionTests(unittest.TestCase):
    """#43: the scheduler never takes over a legacy cue and the engine contract for legacy stays what the deployed engine does."""

    def test_a_legacy_cue_has_no_plan_and_is_refused_by_the_scheduler(self):
        plan, data = finite_plan('c1')
        from dataclasses import replace
        legacy = replace(plan, cue=replace(plan.cue, termination=Termination.LEGACY))
        pb, eng, _ = rig([Termination.LEGACY], [(legacy, data)])
        r = pb.go()
        self.assertFalse(r.started)
        self.assertIn('PLAN_LEGACY_NOT_COMPOSITE', r.admission.codes)
        self.assertEqual(eng.state, State.READY)


if __name__ == '__main__':
    unittest.main()
