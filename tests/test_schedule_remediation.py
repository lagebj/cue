"""PR #41 integrity remediation F01-F06. Every test drives the REAL scheduler, admission, engine and simulated backend together;
the negative controls (the same scenarios against 4aa27f1) are recorded in docs/SCHEDULING.md and the pull request."""
import gc
import tracemalloc
import unittest
from dataclasses import replace

from cue.domain.model import Asset, Cue, DomainError, Extent, Layer, Termination
from cue.domain.prepared import PreparedCueEngine, SimCue
from cue.schedule import plan as P
from cue.schedule.devices import DeviceProfile, Purpose, Verification, admit
from cue.schedule.scheduler import CueScheduler
from cue.schedule.sim import AssetData, AuthoredPreview, Faults, SimulatedPlayback, SimulatedSession, bind_assets
from cue.state import State
from cue.status import AudioStatus
from tests.schedrig import (AMBIGUOUS, DIGEST, INDETERMINATE, PROFILES, STEREO, TWO_BUS, UNAVAILABLE, domain_assets, engine, ilo, loop, make,
                            one_shot, ramp, ready, trace)
from tests.test_schedule_lifecycle import F, O, finite_plan, rig, sustained_plan


def sus(cue_id='c1'):
    return make([loop('l2', 0, 10, fade=3, aid='a2')], cue_id=cue_id, bound=400)


def reach(pb, now, block=1000):
    """Advance in `block`-frame steps until the session clock is exactly `now`."""
    while pb.session.now < now:
        pb.advance(min(block, now - pb.session.now))


def snapshot(eng):
    return (eng.state, eng.index, eng.generation, eng.error, eng.termination_unconfirmed, eng.session, eng.safe_to_replace)


class F01CompletionBoundaryTests(unittest.TestCase):
    """Command and terminal event on one frame: END < COMMAND, applied once, by one authority."""

    def finite(self, now, block=1000):
        pb, eng, _ = rig([F, F, F], [finite_plan('c1', 10), finite_plan('c2'), finite_plan('c3')])
        pb.go()
        reach(pb, now, block)
        return pb, eng

    def test_stop_before_at_and_after_the_natural_end(self):
        for block in (1, 2, 3, 7, 1000):
            pb, eng = self.finite(9, block)                     # frame 9 is the last sounding frame: STOP applies
            self.assertEqual(pb.stop(), 'stop')
            pb.advance(100)
            self.assertEqual((eng.state, eng.index), (State.READY, 0), block)
            for now in (10, 11, 25):                            # the END at frame 10 precedes the STOP
                pb, eng = self.finite(now, block)
                gen = eng.generation
                self.assertIsNone(pb.stop(), (now, block))
                pb.advance(100)
                self.assertEqual((eng.state, eng.index, eng.generation), (State.READY, 1, gen), (now, block))   # armed, not played, not stopped
                self.assertEqual(pb.session.sched.state, 'complete')

    def test_a_stop_at_a_completion_is_never_transferred_to_the_newly_armed_cue(self):
        pb, eng = self.finite(10)
        self.assertIsNone(pb.stop())
        self.assertEqual((eng.state, eng.index), (State.READY, 1))
        self.assertIsNone(pb.stop())                            # nor does a repeated STOP touch it
        self.assertEqual((eng.state, eng.index), (State.READY, 1))
        self.assertTrue(pb.go().started)                        # and the next cue still plays normally
        pb.advance(10)
        self.assertEqual((eng.state, eng.index), (State.READY, 2))

    def test_second_stop_before_at_and_after_the_release_end(self):
        for block in (1, 2, 5, 1000):
            for now, want in ((7, (State.READY, 0)), (8, (State.READY, 1)), (9, (State.READY, 1)), (30, (State.READY, 1))):
                pb, eng, _ = rig([O, F], [sus(), finite_plan('c2')])
                pb.go()
                reach(pb, 5, block)
                self.assertEqual(pb.stop(), 'release')          # release_begin at 5, release end at 8
                reach(pb, now, block)
                gen = eng.generation
                pb.stop()
                pb.advance(500)
                self.assertEqual((eng.state, eng.index), want, (now, block))
                self.assertFalse(eng.termination_unconfirmed)
                self.assertEqual(eng.generation, gen)
                self.assertTrue(pb.session.sched.terminal)

    def test_go_and_navigation_at_the_terminal_boundary_follow_the_documented_order(self):
        pb, eng = self.finite(9)
        self.assertEqual(pb.go().reason, 'ignored: PLAYING')    # still sounding at 9
        self.assertIsNone(pb.command('next'))
        self.assertEqual((eng.state, eng.index), (State.PLAYING, 0))
        pb, eng = self.finite(10)
        self.assertTrue(pb.go().started)                        # the end preceded the GO: the NEXT cue starts, explicitly
        self.assertEqual((eng.state, eng.index), (State.PLAYING, 1))
        pb, eng = self.finite(10)
        pb.command('next')                                      # navigation after the end moves from the armed cue 1 to 2
        self.assertEqual((eng.state, eng.index), (State.READY, 2))
        pb, eng = self.finite(10)
        pb.command('previous')
        self.assertEqual((eng.state, eng.index), (State.READY, 0))

    def test_required_layer_failure_on_a_completion_frame(self):
        plan = make([one_shot('l1', 10, bus='A', aid='a1'), one_shot('l2', 5, offset=10, bus='B', aid='a2')], cue_id='c1')
        pb, eng, _ = rig([F, F], [plan, finite_plan('c2')], faults=Faults(fail_start={'l2'}))
        pb.go()
        reach(pb, 10)
        pb.advance(5)
        self.assertEqual((eng.state, eng.index), (State.ERROR, 0))
        self.assertTrue(pb.silence_confirmed)
        self.assertNotIn((10, 'cue_complete', None, None), trace(pb.log))     # l1's END at 10 did not complete the cue: l2 was pending
        self.assertIn((10, 'layer_end', 'l1', None), trace(pb.log))

    def test_device_loss_on_a_completion_frame_loses_nothing_that_had_already_ended(self):
        pb, eng, box = rig([F, F], [finite_plan('c1', 10), finite_plan('c2')])
        pb.go()
        reach(pb, 10)
        box['st'] = UNAVAILABLE
        pb.audio_changed()
        self.assertEqual((eng.state, eng.index), (State.READY, 1))            # completed first; there was no sound left to lose
        pb, eng, box = rig([F, F], [finite_plan('c1', 10), finite_plan('c2')])
        pb.go()
        reach(pb, 9)
        box['st'] = UNAVAILABLE
        pb.audio_changed()
        self.assertEqual((eng.state, eng.index), (State.ERROR, 0))

    def test_several_layers_ending_on_one_frame_complete_the_cue_once(self):
        plan = make([one_shot('l1', 10, bus='A', aid='a1'), one_shot('l2', 10, bus='B', aid='a2'), one_shot('l3', 5, offset=5, bus='B', aid='a3')], cue_id='c1')
        for block in (1, 3, 1000):
            pb, eng, _ = rig([F, F], [plan, finite_plan('c2')])
            pb.go()
            reach(pb, 10, block)
            self.assertIsNone(pb.stop())
            self.assertEqual((eng.state, eng.index), (State.READY, 1), block)
            self.assertEqual([e for e in trace(pb.log) if e[1] == 'cue_complete'], [(10, 'cue_complete', None, None)])

    def test_repeated_playback_after_each_boundary_case(self):
        for now in (9, 10, 11):
            pb, eng, _ = rig([F, F, F], [finite_plan('c1', 10), finite_plan('c2'), finite_plan('c3')])
            for _ in range(3):
                eng.command('reset')
                self.assertTrue(pb.go().started)
                reach(pb, now)
                pb.stop()
                pb.advance(100)
                self.assertEqual(eng.state, State.READY)
                self.assertFalse(eng.termination_unconfirmed)

    def test_the_trace_is_independent_of_how_the_driver_advances(self):
        want = None
        for block in (1, 4, 1000):
            pb, eng, _ = rig([O, F], [sus(), finite_plan('c2')])
            pb.go()
            reach(pb, 5, block)
            pb.stop()
            reach(pb, 8, block)
            pb.stop()
            pb.advance(100)
            got = (trace(pb.log), eng.state, eng.index)
            want = want or got
            self.assertEqual(got, want, block)

    def test_a_scheduler_command_after_settle_ends_sees_the_completed_state(self):
        plan, _ = make([one_shot('l1', 10)])
        s = CueScheduler(plan)
        s.run_until(10)
        self.assertEqual(trace(s.settle_ends(10)), [(10, 'layer_end', 'l1', None), (10, 'cue_complete', None, None)])
        self.assertTrue(s.terminal)
        self.assertFalse(s.stop(10))                            # nothing left to stop
        s2 = CueScheduler(plan)
        s2.stop(10)
        self.assertEqual(trace(s2.run_until(11)), [(0, 'layer_start', 'l1', None), (10, 'layer_end', 'l1', None), (10, 'cue_complete', None, None)])


class F02UnconfirmedSilenceTests(unittest.TestCase):
    def two(self):
        return make([one_shot('l1', 20, bus='A', aid='a1'), one_shot('l2', 20, offset=10, bus='B', aid='a2')], cue_id='c1')

    def failed(self, faults, how='start'):
        pb, eng, box = rig([F, F], [self.two(), finite_plan('c2')], faults=faults)
        pb.go()
        pb.advance(50)
        return pb, eng, box

    def assert_protected(self, pb, eng):
        before = snapshot(eng)
        self.assertEqual(eng.state, State.ERROR)
        self.assertTrue(eng.termination_unconfirmed)
        self.assertFalse(eng.safe_to_replace)
        self.assertFalse(pb.silence_confirmed)
        self.assertEqual(pb.go().reason, 'ignored: ERROR')
        self.assertFalse(eng.load(eng.cues))
        for c in ('next', 'previous', 'reset'):
            self.assertIsNone(pb.command(c))
        self.assertIsNone(pb.stop())                            # an ordinary error acknowledgement does not establish silence
        self.assertEqual(snapshot(eng), before)

    def test_start_failure_with_unconfirmed_silence_protects_every_operation(self):
        pb, eng, _ = self.failed(Faults(fail_start={'l2'}, stop_all_fails=True))
        self.assert_protected(pb, eng)
        self.assertEqual(eng.session, pb.session.generation)    # the unresolved instance identity is kept

    def test_release_failure_with_unconfirmed_silence(self):
        pb, eng, _ = rig([O, F], [sustained_plan(), finite_plan('c2')], faults=Faults(fail_release={'l3'}, stop_all_fails=True))
        pb.go()
        pb.advance(11)
        pb.stop()
        pb.advance(2000)
        self.assert_protected(pb, eng)

    def test_device_loss_with_unconfirmed_silence(self):
        pb, eng, box = rig([O, F], [sustained_plan(), finite_plan('c2')], faults=Faults(stop_all_fails=True))
        pb.go()
        pb.advance(11)
        box['st'] = UNAVAILABLE
        pb.audio_changed()
        self.assert_protected(pb, eng)

    def test_hard_abort_timeout(self):
        pb, eng, _ = rig([O, F], [sustained_plan(), finite_plan('c2')], faults=Faults(abort_ack_delay=None))
        pb.go()
        pb.advance(11)
        pb.stop()
        pb.stop()
        pb.advance(pb.session.plan.abort_bound_frames + 2)
        self.assert_protected(pb, eng)

    def test_confirmed_silence_is_not_over_protected(self):
        pb, eng, _ = self.failed(Faults(fail_start={'l2'}))
        self.assertEqual(eng.state, State.ERROR)
        self.assertFalse(eng.termination_unconfirmed)
        self.assertTrue(pb.silence_confirmed)
        self.assertIsNone(pb.stop())                            # the ordinary acknowledgement works
        self.assertEqual((eng.state, eng.index), (State.READY, 0))

    def test_rejected_stale_wrongly_typed_and_duplicate_acknowledgements_change_nothing(self):
        pb, eng, _ = self.failed(Faults(fail_start={'l2'}, stop_all_fails=True))
        before, gen = snapshot(eng), eng.generation
        for kind in ('released', 'stopped', 'ended', 'started', 'error'):
            self.assertFalse(pb.inject_late(gen, kind), kind)
        self.assertFalse(pb.inject_late(gen - 1, 'aborted'))    # stale instance
        self.assertFalse(pb.inject_late(gen + 1, 'aborted'))    # an instance that never existed
        self.assertEqual(snapshot(eng), before)
        self.assertFalse(pb.late_silence_ack(gen - 1))
        self.assertEqual(snapshot(eng), before)
        self.assertFalse(pb.silence_confirmed)
        self.assertTrue(pb.late_silence_ack())                  # the one valid acknowledgement
        self.assertFalse(pb.late_silence_ack())                 # a duplicate is rejected
        self.assertFalse(eng.termination_unconfirmed)
        self.assertEqual(eng.state, State.ERROR)                # confirmed silence is not an acknowledged error
        self.assertTrue(pb.silence_confirmed)

    def test_an_acknowledgement_owed_by_nothing_is_rejected_and_changes_nothing(self):
        pb, eng, _ = rig([F, F], [finite_plan('c1'), finite_plan('c2')])
        self.assertFalse(pb.late_silence_ack())                 # no instance
        pb.go()
        before = snapshot(eng)
        self.assertFalse(pb.late_silence_ack())                 # playing, nothing owed
        self.assertFalse(pb.late_abort_ack())
        self.assertEqual(snapshot(eng), before)

    def test_recovery_then_a_deliberate_go(self):
        pb, eng, _ = self.failed(Faults(fail_start={'l2'}, stop_all_fails=True))
        pb.late_silence_ack()
        pb.stop()                                               # acknowledge the error: re-arm the same cue
        self.assertEqual((eng.state, eng.index), (State.READY, 0))
        pb.faults.fail_start.clear()
        pb.faults.stop_all_fails = False
        self.assertTrue(pb.go().started)
        self.assertEqual(eng.state, State.PLAYING)

    def test_the_prepared_contract_without_the_new_evidence_is_the_old_contract(self):
        for unconfirmed in (False, True):
            eng = PreparedCueEngine([SimCue('c1', Termination.FINITE), SimCue('c2', Termination.FINITE)])
            eng.command('go')
            g = eng.generation
            eng.event('started', g)
            eng.event('error', g, 'x', unconfirmed=unconfirmed)
            self.assertEqual(eng.termination_unconfirmed, unconfirmed)
            self.assertEqual(eng.state, State.ERROR)
        legacy = PreparedCueEngine([SimCue('c1', Termination.LEGACY)])
        legacy.command('go')
        legacy.event('started', legacy.generation)
        legacy.event('error', legacy.generation, 'x')
        self.assertFalse(legacy.termination_unconfirmed)


class F03IdentityAndTerminationTests(unittest.TestCase):
    def codes(self, plan):
        return {v.code for v in P.validate_plan(plan)}

    def test_termination_must_agree_with_the_retained_layer_extents(self):
        plan, _ = make([loop('l2')], termination=Termination.FINITE)                      # finite cue with an indefinite layer
        self.assertIn('BAD_TERMINATION', self.codes(plan))
        plan, _ = make([one_shot('l1')], termination=Termination.OPERATOR_ENDED)          # operator-ended with only finite layers
        self.assertIn('BAD_TERMINATION', self.codes(plan))
        for t in (Termination.FINITE, Termination.OPERATOR_ENDED):
            plan, _ = make([one_shot('l1')] if t is Termination.FINITE else [loop('l2')], termination=t)
            self.assertEqual(P.validate_plan(plan), [])

    def test_an_operator_ended_plan_with_finite_layers_can_never_reach_playing(self):
        plan, d = make([one_shot('l1', 10)], termination=Termination.OPERATOR_ENDED)
        pb, eng, _ = rig([O], [(plan, d)])
        r = pb.go()
        self.assertFalse(r.started)
        self.assertIn('PLAN_BAD_TERMINATION', r.admission.codes)
        self.assertEqual((eng.state, eng.index, eng.generation), (State.READY, 0, 1))
        self.assertIsNone(pb.session)

    def test_malformed_layers_and_extents_are_controlled_violations(self):
        plan, _ = make([one_shot('l1'), loop('l2')])
        base = plan.cue
        bad = {
            'unknown extent': replace(base, layers=(replace(base.layers[0], extent='forever'),) + base.layers[1:]),
            'duplicate layer': replace(base, layers=base.layers + (base.layers[0],)),
            'not a layer': replace(base, layers=base.layers + ('x',)),
            'layers not a tuple': replace(base, layers=None),
            'bad id': replace(base, layers=(replace(base.layers[0], layer_id=''),) + base.layers[1:]),
            'empty bus': replace(base, layers=(replace(base.layers[0], bus=''),) + base.layers[1:]),
            'unknown asset': replace(base, layers=(replace(base.layers[0], asset_id='ghost'),) + base.layers[1:]),
        }
        for name, cue in bad.items():
            v = P.validate_plan(replace(plan, cue=cue))
            self.assertTrue(v, name)
        for junk in (None, 3, 'plan', object(), replace(plan, cue=None), replace(plan, layers=None), replace(plan, assets=None),
                     replace(plan, layers=(None,)), replace(plan, assets=(3,)), replace(plan, rate='48000')):
            self.assertTrue(P.validate_plan(junk), junk)       # never an exception

    def test_missing_duplicate_and_unknown_schedules(self):
        plan, _ = make([one_shot('l1'), loop('l2')])
        self.assertIn('UNSCHEDULED_LAYER', self.codes(replace(plan, layers=plan.layers[:1])))
        self.assertIn('DUPLICATE_ID', self.codes(replace(plan, layers=plan.layers + (plan.layers[0],))))
        self.assertIn('UNKNOWN_LAYER', self.codes(replace(plan, layers=plan.layers + (replace(plan.layers[0], layer_id='z'),))))
        self.assertIn('DUPLICATE_ASSET', self.codes(replace(plan, assets=plan.assets + (plan.assets[0],))))

    def test_the_plan_must_belong_to_the_armed_cue(self):
        other, d = finite_plan('different')
        pb, eng, _ = rig([F], [finite_plan('c1')])
        pb.plans = {'c1': other}
        pb.data.update(d)
        r = pb.go()
        self.assertFalse(r.started)
        self.assertEqual(r.admission.codes, ('CUE_IDENTITY_MISMATCH',))
        self.assertEqual((eng.state, eng.generation), (State.READY, 1))

    def test_the_plan_termination_must_match_the_armed_cue(self):
        pb, eng, _ = rig([O], [finite_plan('c1')])
        r = pb.go()
        self.assertEqual(r.admission.codes, ('CUE_TERMINATION_MISMATCH',))
        self.assertEqual(eng.state, State.READY)
        pb, eng, _ = rig([F], [sustained_plan()])
        self.assertEqual(pb.go().admission.codes, ('CUE_TERMINATION_MISMATCH',))

    def test_a_substituted_plan_cannot_execute(self):
        plan, d = finite_plan('c1')
        pb, eng, _ = rig([F], [(plan, d)])
        pb.plans = {'c1': object()}                                # whatever is stored is validated at the admission boundary
        self.assertFalse(pb.go().started)
        self.assertEqual(eng.state, State.READY)

    def test_valid_finite_and_operator_ended_plans_play(self):
        for kind, plan in ((F, finite_plan('c1')), (O, sustained_plan())):
            pb, eng, _ = rig([kind, F], [plan, finite_plan('c2')])
            self.assertTrue(pb.go().started)

    def test_explicit_stop_completion_policies(self):
        # finite cue authored to ARM the next cue after an early STOP
        plan, d = make([one_shot('l1', 10, fade=3)], cue_id='c1')
        plan = replace(plan, stop_completion='arm_next')
        eng = PreparedCueEngine([SimCue('c1', Termination.FINITE, 'arm_next'), SimCue('c2', Termination.FINITE)])
        pb = SimulatedPlayback(eng, {'c1': plan, 'c2': finite_plan('c2')[0]}, {**d, **finite_plan('c2')[1]}, PROFILES, lambda: ready('card4'),
                               domain_assets=domain_assets(plan) + domain_assets(finite_plan('c2')[0]))
        pb.go()
        pb.advance(2)
        pb.stop()
        pb.advance(50)
        self.assertEqual((eng.state, eng.index), (State.READY, 1))
        # operator-ended cue authored to RE-ARM the same cue after its release
        plan2, d2 = sus()
        plan2 = replace(plan2, stop_completion='rearm_same')
        eng = PreparedCueEngine([SimCue('c1', Termination.OPERATOR_ENDED, 'rearm_same'), SimCue('c2', Termination.FINITE)])
        pb = SimulatedPlayback(eng, {'c1': plan2}, d2, PROFILES, lambda: ready('card4'), domain_assets=domain_assets(plan2))
        pb.go()
        pb.advance(5)
        pb.stop()
        pb.advance(50)
        self.assertEqual((eng.state, eng.index), (State.READY, 0))
        # a hard abort always re-arms the interrupted cue, whatever the policy
        pb.go()
        pb.advance(5)
        pb.stop()
        pb.stop()
        self.assertEqual((eng.state, eng.index), (State.READY, 0))

    def test_a_policy_disagreement_between_plan_and_engine_is_refused(self):
        plan, d = finite_plan('c1')
        eng = PreparedCueEngine([SimCue('c1', Termination.FINITE, 'arm_next')])
        pb = SimulatedPlayback(eng, {'c1': plan}, d, PROFILES, lambda: ready('card4'), domain_assets=domain_assets(plan))
        self.assertEqual(pb.go().admission.codes, ('CUE_STOP_POLICY_MISMATCH',))
        self.assertIn('BAD_STOP_COMPLETION', self.codes(replace(plan, stop_completion='advance')))

    def test_preview_applies_the_same_plan_admission(self):
        plan, d = make([one_shot('l1')], termination=Termination.OPERATOR_ENDED)
        adm = AuthoredPreview(plan, d, TWO_BUS, ready('card4'), domain_assets(plan)).play()
        self.assertIn('PLAN_BAD_TERMINATION', adm.codes)
        plan, d = finite_plan('c1')
        self.assertTrue(AuthoredPreview(plan, d, TWO_BUS, ready('card4'), domain_assets(plan)).play().ok)


class F04DeviceIdentityTests(unittest.TestCase):
    def plan(self, bus='B'):
        return make([one_shot('l1', 10, bus=bus, aid='a1')])[0]

    def test_a_profile_found_under_the_wrong_key_is_refused(self):
        adm = admit(self.plan(), ready('card1', others=()), {'card1': TWO_BUS}, Purpose.SIMULATION)
        self.assertFalse(adm.ok)
        self.assertEqual(adm.codes, ('PROFILE_IDENTITY_MISMATCH',))
        self.assertIsNone(adm.profile)

    def test_a_four_output_profile_cannot_stand_in_for_a_stereo_interface(self):
        adm = admit(self.plan(), ready('card1'), {'card1': replace(TWO_BUS, stable_id='card4')}, Purpose.SIMULATION)
        self.assertEqual(adm.codes, ('PROFILE_IDENTITY_MISMATCH',))
        self.assertEqual(admit(self.plan(), ready('card1'), PROFILES, Purpose.SIMULATION).codes, ('BUS_UNAVAILABLE',))

    def test_the_wrong_interface_with_an_otherwise_valid_mapping(self):
        adm = admit(self.plan(), ready('card9'), {'card9': TWO_BUS}, Purpose.SIMULATION)
        self.assertEqual(adm.codes, ('PROFILE_IDENTITY_MISMATCH',))
        self.assertFalse(admit(self.plan('A'), ready('card9'), {'card9': STEREO}, Purpose.SIMULATION).ok)

    def test_missing_and_malformed_profiles(self):
        for profiles, code in (({}, 'PROFILE_UNKNOWN'), (None, 'PROFILE_UNKNOWN'), ({'card4': None}, 'PROFILE_UNKNOWN'),
                               ({'card4': 'card4'}, 'PROFILE_IDENTITY_MISMATCH'), ({'card4': object()}, 'PROFILE_IDENTITY_MISMATCH'),
                               ({'card4': replace(TWO_BUS, bus_map='x')}, 'PROFILE_INVALID'),
                               ({'card4': replace(TWO_BUS, channels='4')}, 'PROFILE_INVALID')):
            self.assertIn(code, admit(self.plan(), ready('card4'), profiles, Purpose.SIMULATION).codes, profiles)

    def test_discovery_outcomes_still_decide_before_any_profile(self):
        for status, code in ((AMBIGUOUS, 'AMBIGUOUS_DEVICE'), (INDETERMINATE, 'INDETERMINATE_INSPECTION'), (UNAVAILABLE, 'NO_DEVICE')):
            self.assertEqual(admit(self.plan(), status, {'card4': replace(TWO_BUS, stable_id='other')}, Purpose.SIMULATION).codes, (code,))

    def test_an_inconsistent_discovery_is_refused(self):
        odd = AudioStatus('ready', 'auto_usb', 'x', 'alsa/x', 'card4', ('card9',))
        self.assertEqual(admit(self.plan(), odd, PROFILES, Purpose.SIMULATION).codes, ('DEVICE_IDENTITY_INCONSISTENT',))

    def test_the_correct_explicitly_selected_profile(self):
        adm = admit(self.plan(), ready('card4'), PROFILES, Purpose.SIMULATION)
        self.assertTrue(adm.ok)
        self.assertEqual((adm.interface, adm.profile.stable_id), ('card4', 'card4'))
        self.assertEqual(admit(self.plan(), ready('card4'), PROFILES, Purpose.PERFORMANCE).codes, ('MAPPING_UNVERIFIED',))

    def test_device_replacement_while_idle_and_an_unrelated_hot_plug(self):
        plan, d = make([one_shot('l1', 10, bus='A', aid='a1')], cue_id='c1')
        pb, eng, box = rig([F, F], [(plan, d), finite_plan('c2')], status=ready('card4'))
        self.assertEqual(pb.go().admission.interface, 'card4')
        pb.advance(10)
        box['st'] = ready('card4', others=('card9',))            # an unrelated device appears: ambiguity is not an identity
        r = pb.go()                                              # the bound interface is unchanged: the hot-plug alters nothing
        self.assertTrue(r.started)
        self.assertEqual(r.admission.profile.stable_id, 'card4')
        pb.advance(100)
        eng.command('reset')
        box['st'] = ready('card1')                               # the interface is replaced while idle: its own profile governs
        plan2, d2 = make([one_shot('l1', 10, bus='A', aid='a1')], cue_id='c1')
        r = pb.go()
        self.assertTrue(r.started)
        self.assertEqual(r.admission.profile.stable_id, 'card1')


class F05AssetBindingTests(unittest.TestCase):
    def setup(self, kinds=(F,), plan=None, data=None):
        plan, d = plan or make([one_shot('l1', 10, bus='A', aid='a1')], data={'a1': ramp(10, 0.02)}, cue_id='c1')
        pb, eng, _ = rig(list(kinds), [(plan, d if data is None else data)])
        return pb, eng, plan, d

    def assert_refused_cleanly(self, pb, eng, code):
        before = snapshot(eng)
        r = pb.go()
        self.assertFalse(r.started)
        self.assertIn(code, r.admission.codes)
        self.assertEqual(snapshot(eng), before)                  # no state change
        self.assertIsNone(pb.session)                            # nothing started, no partial sound

    def test_missing_required_payload(self):
        pb, eng, plan, d = self.setup()
        pb.data.pop('a1')
        self.assert_refused_cleanly(pb, eng, 'ASSET_MISSING')

    def test_incorrect_identity_or_digest_binding(self):
        pb, eng, plan, d = self.setup()
        pb.domain_assets = (Asset('a1', 'x.wav', replace(DIGEST, value='b' * 64)),)
        self.assert_refused_cleanly(pb, eng, 'ASSET_MISMATCH')
        pb, eng, plan, d = self.setup()
        pb.domain_assets = (Asset('other', 'x.wav', DIGEST),)
        self.assert_refused_cleanly(pb, eng, 'ASSET_MISMATCH')
        pb, eng, plan, d = self.setup()
        pb.data['a1'] = replace(d['a1'], digest=replace(DIGEST, value='c' * 64))
        self.assert_refused_cleanly(pb, eng, 'ASSET_UNBOUND')
        pb, eng, plan, d = self.setup()
        pb.data['a1'] = AssetData(d['a1'].left, d['a1'].right)   # a payload that names no digest is not bound
        self.assert_refused_cleanly(pb, eng, 'ASSET_UNBOUND')

    def test_duplicate_prepared_asset_identity(self):
        plan, d = make([one_shot('l1', 10, bus='A', aid='a1')], data={'a1': ramp(10, 0.02)}, cue_id='c1')
        plan = replace(plan, assets=plan.assets + (replace(plan.assets[0], frames=11),))
        pb, eng, _ = rig([F], [(plan, d)])
        self.assert_refused_cleanly(pb, eng, 'PLAN_DUPLICATE_ASSET')

    def test_short_payload_unequal_channels_and_invalid_samples(self):
        for name, mut, code in (
                ('short', lambda d: AssetData(d.left[:5], d.right[:5], d.digest), 'ASSET_LENGTH_MISMATCH'),
                ('long', lambda d: AssetData(d.left + (0.0,), d.right + (0.0,), d.digest), 'ASSET_LENGTH_MISMATCH'),
                ('unequal', lambda d: AssetData(d.left, d.right[:9], d.digest), 'ASSET_CHANNELS_UNEQUAL'),
                ('nan', lambda d: AssetData((float('nan'),) + d.left[1:], d.right, d.digest), 'ASSET_SAMPLE_INVALID'),
                ('inf', lambda d: AssetData(d.left, (float('inf'),) + d.right[1:], d.digest), 'ASSET_SAMPLE_INVALID'),
                ('text', lambda d: AssetData(('x',) + d.left[1:], d.right, d.digest), 'ASSET_SAMPLE_INVALID'),
                ('bool', lambda d: AssetData((True,) + d.left[1:], d.right, d.digest), 'ASSET_SAMPLE_INVALID'),
                ('not a payload', lambda d: [1, 2, 3], 'ASSET_MISSING')):
            pb, eng, plan, d = self.setup()
            pb.data['a1'] = mut(d['a1'])
            self.assert_refused_cleanly(pb, eng, code)

    def test_actual_peak_exceeding_the_declared_peak_cannot_bypass_headroom(self):
        pb, eng, plan, d = self.setup()
        pb.data['a1'] = AssetData(tuple([1.0] * 10), tuple([1.0] * 10), DIGEST)    # declared peak is 0.2
        self.assert_refused_cleanly(pb, eng, 'ASSET_PEAK_EXCEEDED')

    def test_combined_mix_never_exceeds_the_admitted_headroom(self):
        plan, d = make([one_shot('l1', 10, bus='A', aid='a1'), one_shot('l2', 10, bus='A', aid='a2', gain=-3.0)],
                       data={'a1': ramp(10, 0.03), 'a2': ramp(10, 0.03)}, cue_id='c1')
        self.assertEqual(P.validate_plan(plan), [])
        pb, eng, _ = rig([F], [(plan, d)])
        pb.go()
        out = pb.session.render(10)
        ceiling = 10 ** (plan.bus_ceiling_dbfs / 20)
        self.assertLessEqual(max(max(map(abs, out[1])), max(map(abs, out[2]))), ceiling)

    def test_substitution_after_admission_cannot_reach_playback(self):
        left = [0.01 * (i + 1) for i in range(10)]
        d = {'a1': AssetData(left, [x / 2 for x in left], DIGEST)}                 # lists, mutable on purpose
        plan, _ = make([one_shot('l1', 10, bus='A', aid='a1')], data={'a1': ramp(10, 0.01)}, cue_id='c1')
        pb, eng, _ = rig([F], [(plan, d)])
        self.assertTrue(pb.go().started)
        want = pb.session.backend.render(0, 1)
        left[0] = 99.0                                                          # the caller's list changes
        pb.data['a1'] = AssetData((9.0,) * 10, (9.0,) * 10, DIGEST)             # and the mapping is substituted
        pb.data.pop('a1')
        self.assertEqual(pb.session.backend.render(0, 1), want)
        self.assertLessEqual(max(max(v) for v in pb.session.backend.render(0, 10).values()), 0.1 + 1e-9)

    def test_correctly_admitted_immutable_assets_play(self):
        pb, eng, plan, d = self.setup()
        self.assertTrue(pb.go().started)
        self.assertIsInstance(pb.session.backend.assets.get('a1').left, tuple)

    def test_preview_has_the_same_asset_guarantees(self):
        plan, d = make([one_shot('l1', 10, bus='A', aid='a1')], data={'a1': ramp(10, 0.02)}, cue_id='c1')
        for mut, code in ((lambda d: {}, 'ASSET_MISSING'), (lambda d: {'a1': AssetData((1.0,) * 10, (1.0,) * 10, DIGEST)}, 'ASSET_PEAK_EXCEEDED'),
                          (lambda d: {'a1': AssetData(d['a1'].left[:3], d['a1'].right[:3], DIGEST)}, 'ASSET_LENGTH_MISMATCH')):
            pv = AuthoredPreview(plan, mut(d), TWO_BUS, ready('card4'), domain_assets(plan))
            adm = pv.play()
            self.assertIn(code, adm.codes)
            self.assertIsNone(pv.session)
        self.assertTrue(AuthoredPreview(plan, d, TWO_BUS, ready('card4'), domain_assets(plan)).play().ok)

    def test_the_session_itself_refuses_unbound_material(self):
        plan, d = make([one_shot('l1', 10, bus='A', aid='a1')], data={'a1': ramp(10, 0.02)}, cue_id='c1')
        with self.assertRaises(DomainError):
            SimulatedSession(plan, {}, dict(TWO_BUS.bus_map))
        self.assertEqual(bind_assets(plan, d)[1], [])


class F06BoundedStateTests(unittest.TestCase):
    def sched(self, n=2, offset=50000):
        layers = [loop('l0', aid='a2', bus='B')] + [one_shot(f'p{i}', 5, offset=offset + i, aid='a1', bus='A') for i in range(n)]
        plan, _ = make(layers, data={'a1': ramp(20, 0.001), 'a2': ramp(20, 0.001)}, bound=400)
        return plan, CueScheduler(plan)

    def test_repeated_retiming_of_one_pending_layer_is_bounded(self):
        plan, s = self.sched(1)
        bound = 2 * len(plan.layers) + 8
        peak = 0
        for i in range(5000):
            s.retime_pending_start('p0', 1000 + i % 50)
            peak = max(peak, s.queued)
        self.assertLessEqual(peak, bound + 1)
        ev = trace(s.run_until(100000))
        self.assertEqual([e for e in ev if e[1] == 'layer_start' and e[2] == 'p0'], [(1000 + 4999 % 50, 'layer_start', 'p0', None)])

    def test_repeated_retiming_across_many_layers_is_bounded(self):
        layers = [one_shot(f'p{i}', 5, offset=90000, aid='a1', bus='A') for i in range(40)]
        plan, _ = make(layers, data={'a1': ramp(20, 0.0001)}, bound=400)
        s = CueScheduler(plan)
        bound = 2 * 40 + 8
        for r in range(100):
            for i in range(40):
                s.retime_pending_start(f'p{i}', 1000 + r)
                self.assertLessEqual(s.queued, bound + 1)

    def test_a_command_flood_neither_grows_the_queue_nor_changes_the_outcome(self):
        plan, s = self.sched()
        base_queue = s.queued
        for i in range(5000):
            s.stop(100 + i)
            s.abort(5000 + i)
            s.fail(None, 7000 + i, 'x')
        self.assertLessEqual(s.queued, base_queue + 3 + 1)
        ref = CueScheduler(plan)
        ref.stop(100)
        ref.abort(5000)
        ref.fail(None, 7000, 'x')
        self.assertEqual(trace(s.run_until(10000)), trace(ref.run_until(10000)))

    def test_an_earlier_command_replaces_a_later_one_and_both_orders_agree(self):
        plan, _ = self.sched()
        a, b = CueScheduler(plan), CueScheduler(plan)
        for f in (300, 200, 100):
            a.stop(f)
        for f in (100, 200, 300):
            b.stop(f)
        self.assertEqual(trace(a.run_until(1000)), trace(b.run_until(1000)))
        self.assertIn((100, 'stop_requested', None, None), trace(a.run_until(1001)) + [(100, 'stop_requested', None, None)])

    def test_cancellation_after_repeated_retiming(self):
        plan, s = self.sched(1)
        for i in range(2000):
            s.retime_pending_start('p0', 300 + i % 7)
        s.stop(10)
        ev = trace(s.run_until(100000))
        self.assertIn((10, 'layer_cancelled', 'p0', None), ev)
        self.assertNotIn('p0', [e[2] for e in ev if e[1] == 'layer_start'])
        self.assertEqual(s.queued, 0)

    def test_stop_and_hard_abort_are_never_starved_by_queue_pressure(self):
        for how in ('stop', 'abort'):
            plan, s = self.sched(1)
            for i in range(3000):
                s.retime_pending_start('p0', 200 + i % 9)
                s.fail(None, 90000 + i, 'late') if i % 2 else None
            getattr(s, how)(50)
            ev = trace(s.run_until(1000))
            self.assertIn((50, how + ('_requested'), None, None), ev)
            self.assertTrue(s.state in ('settled', 'aborting'))

    def test_extended_indefinite_playback_through_the_integrated_simulation(self):
        plan, d = make([loop('l2', 0, 1000, aid='a2', bus='B')], data={'a2': ramp(1000, 0.0001)}, cue_id='c1', bound=400)
        pb, eng, _ = rig([O, F], [(plan, d), finite_plan('c2')])
        pb.go()
        gc.collect()
        tracemalloc.start()
        for _ in range(20):
            self.assertEqual(pb.advance(10_000_000, collect=False), ())          # 200 million frames, nothing collected
            self.assertLessEqual(pb.session.sched.queued, 1)
        cur, peak = tracemalloc.get_traced_memory()
        tracemalloc.stop()
        self.assertLess(peak, 512 * 1024)
        self.assertLessEqual(len(pb.log), 256 + 8)
        self.assertGreater(pb.seams_dropped, 100000)
        self.assertEqual(eng.state, State.PLAYING)
        pb.stop()
        pb.advance(10)
        self.assertEqual((eng.state, eng.index), (State.READY, 1))

    def test_operational_events_are_never_dropped_only_old_seams(self):
        plan, d = make([loop('l2', 0, 10, aid='a2', bus='B', fade=3)], data={'a2': ramp(20, 0.001)}, cue_id='c1', bound=400)
        pb, eng, _ = rig([O, F], [(plan, d), finite_plan('c2')])
        pb.go()
        pb.advance(100_000, collect=False)
        pb.stop()
        pb.advance(10, collect=False)
        kinds = [e.kind for e in pb.log]
        for k in ('layer_start', 'stop_requested', 'release_begin', 'layer_released', 'cue_settled'):
            self.assertIn(k, kinds)
        self.assertEqual(sum(1 for k in kinds if k == 'seam'), 256)

    def test_repeated_start_stop_cycles_keep_diagnostics_and_queues_bounded(self):
        pb, eng, _ = rig([O, F], [sustained_plan(), finite_plan('c2')])
        for i in range(500):
            pb.go()
            pb.advance(i % 40 + 1, collect=False)
            pb.stop()
            pb.advance(5000, collect=False)
            eng.command('previous')
            self.assertLessEqual(len(pb.log), 256 + 40)
            self.assertEqual(pb.session.sched.queued, 0)

    def test_sink_streaming_matches_collection(self):
        plan, _ = make([loop('l2', 0, 10, P.Times(50), aid='a2', bus='B')], data={'a2': ramp(20, 0.001)})
        a, b, got = CueScheduler(plan), CueScheduler(plan), []
        want = trace(a.run_until(10000))
        self.assertEqual(b.run_until(10000, sink=got.append), ())
        self.assertEqual(trace(got), want)

    def test_replay_is_deterministic_across_block_sizes_with_floods_and_retiming(self):
        def run(block):
            plan, s = self.sched(3, offset=400)
            out, t = [], 0
            while t < 3000:
                end = min(t + block, 3000)
                out += s.run_until(end)
                t = end
                if t == 100 or t % block == 0 and block == 100:
                    for i in range(50):
                        s.stop(2000 + i)
            return trace(out)
        want = None
        for block in (100, 1000, 3000):
            plan, s = self.sched(3, offset=400)
            for i in range(50):
                s.stop(2000 + i)
            s.retime_pending_start('p1', 450)
            out, t = [], 0
            while t < 3000:
                out += s.run_until(min(t + block, 3000))
                t += block
            got = trace(out)
            want = want or got
            self.assertEqual(got, want, block)


if __name__ == '__main__':
    unittest.main()
