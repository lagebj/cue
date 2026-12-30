"""The experimental physical executor over the REAL V5 lifecycle, on FAKE and ALSA-null devices. SIMULATED / null-device evidence only:
no sound is made, no hardware is touched, and nothing here is a statement about any interface (docs/PHYSICAL-PLAYBACK.md)."""
import unittest

from cue.domain.prepared import PreparedCueEngine, SimCue
from cue.schedule import plan as P
from cue.schedule.devices import DeviceProfile, Purpose, Verification
from cue.schedule.sim import Faults, SimulatedPlayback
from cue.state import State
from cue.status import AudioStatus
from experiments.physical_playback import measure
from experiments.physical_playback import output as O
from experiments.physical_playback import pcm, playback as PB, scenario
from experiments.physical_playback.runner import ROUTE, build_rig
from tests import schedrig as R

RATE, BLOCK = 48000, 256


def rig(dev=None, **kw):
    dev = dev or O.FakeOutput(capture_limit_frames=1 << 22)
    ph, markers = build_rig(dev, rate=RATE, block=BLOCK, **kw)
    return ph, dev, markers


def started(dev=None, **kw):
    ph, dev, mk = rig(dev, **kw)
    ph.open()
    assert ph.go().started
    return ph, dev, mk


def chans(dev, n=4):
    return pcm.deinterleave(bytes(dev.captured), n, dev.params.fmt)


class Admission(unittest.TestCase):
    def test_nothing_starts_before_the_device_is_explicitly_opened(self):
        ph, dev, _ = rig()
        gen = ph.pb.engine.generation
        r = ph.go()
        self.assertFalse(r.started)
        self.assertIn('OUTPUT_NOT_OPEN', r.reason)
        self.assertEqual((ph.pb.engine.state, ph.pb.engine.generation), (State.READY, gen))
        self.assertEqual(len(dev.captured), 0)

    def test_construction_and_import_open_nothing(self):
        ph, dev, _ = rig()
        self.assertFalse(dev.opened)

    def test_an_unavailable_device_fails_the_open_and_starts_nothing(self):
        ph, dev, _ = rig(O.FakeOutput(open_fails='device busy'))
        with self.assertRaises(O.DeviceUnavailable):
            ph.open()
        self.assertFalse(ph.go().started)

    def test_a_device_that_grants_something_else_is_closed_and_refused(self):
        for grant in (O.Granted(44100, 4, 'S32_LE', 256, 1024), O.Granted(48000, 2, 'S32_LE', 256, 1024)):
            dev = O.FakeOutput(grant=grant)
            ph, _, _ = rig(dev)
            with self.assertRaises(O.ParametersMismatch):
                ph.open()
            self.assertFalse(dev.opened)
            self.assertIsNone(ph.granted)
            self.assertFalse(ph.go().started)

    def test_unverified_routing_refuses_the_cue_before_any_sound(self):
        ph, dev, _ = rig(verification=Verification.UNVERIFIED)
        ph.open()
        r = ph.go()
        self.assertFalse(r.started)
        self.assertIn('MAPPING_UNVERIFIED', r.reason)
        self.assertEqual((ph.pb.engine.state, len(dev.captured)), (State.READY, 0))

    def test_performance_purpose_refuses_an_operator_observed_profile(self):
        ph, dev, _ = rig(purpose=Purpose.PERFORMANCE)
        ph.open()
        self.assertIn('MAPPING_UNVERIFIED', ph.go().reason)
        self.assertEqual(len(dev.captured), 0)

    def test_ambiguous_and_indeterminate_and_missing_identity_refuse(self):
        for st, code in ((AudioStatus('ambiguous', 'explicit', 'two', interfaces=('a', 'b')), 'AMBIGUOUS_DEVICE'),
                         (AudioStatus('unavailable', 'explicit', 'x', indeterminate=True), 'INDETERMINATE_INSPECTION'),
                         (AudioStatus('unavailable', 'explicit', 'x'), 'NO_DEVICE')):
            ph, dev, _ = rig(status=st)
            ph.open()
            r = ph.go()
            self.assertFalse(r.started)
            self.assertIn(code, r.reason)
            self.assertEqual(len(dev.captured), 0)

    def test_a_stereo_only_interface_never_mirrors_or_downmixes_the_second_bus(self):
        stereo = DeviceProfile('experiment', (RATE,), 2, (('A', (1, 2)),), Verification.SIMULATED)
        dev = O.FakeOutput()
        ph, _ = build_rig(dev, rate=RATE, channels=2, block=BLOCK, profile=stereo)
        ph.open()
        r = ph.go()
        self.assertFalse(r.started)
        self.assertIn('BUS_UNAVAILABLE', r.reason)
        self.assertEqual(len(dev.captured), 0)

    def test_a_stream_that_does_not_match_the_admitted_profile_refuses(self):
        prof = DeviceProfile('experiment', (RATE,), 6, tuple(ROUTE.items()), Verification.SIMULATED)
        ph, _ = build_rig(O.FakeOutput(), rate=RATE, channels=4, block=BLOCK, profile=prof)
        ph.open()
        self.assertIn('STREAM_MISMATCH', ph.go().reason)

    def test_the_simulated_presumptions_are_refused_as_a_configuration(self):
        plan, data, _ = scenario.two_bus_cue()
        eng = PreparedCueEngine([SimCue(plan.cue.cue_id, plan.cue.termination)])
        for f in (Faults(), Faults(abort_ack_delay=None, stop_all_fails=False), Faults(abort_ack_delay=0, stop_all_fails=True)):
            sp = SimulatedPlayback(eng, {}, {}, {}, lambda: None, faults=f, domain_assets=())
            with self.assertRaises(ValueError):
                PB.PhysicalPlayback(sp, O.FakeOutput(), O.OpenParams('null', RATE, 4, 'S32_LE', 256, 1024))


class Interleaving(unittest.TestCase):
    def test_the_buses_land_on_their_own_channels_and_others_stay_digitally_silent(self):
        ph, dev, _ = rig(channels=6, card_id='six')
        ph.open()
        ph.go()
        ph.pump(40)
        c = chans(dev, 6)
        for k in range(4):
            self.assertTrue(any(v != 0.0 for v in c[k]), k)
        for k in (4, 5):
            self.assertTrue(all(v == 0.0 for v in c[k]), k)

    def test_bus_b_content_is_independent_of_bus_a_and_offset_by_exactly_the_authored_frames(self):
        ph, dev, mk = started()
        ph.pump(100)
        c = chans(dev)
        exp = scenario.expected_onsets(mk, ROUTE, len(c[0]))
        r = measure.analyse(c, RATE, BLOCK, exp, 'digital', expected_frames=len(c[0]))
        self.assertTrue(r['all_conclusive_and_within_tolerance'])
        self.assertEqual(all(r['channels'][k]['max_abs_deviation_frames'] == 0 for k in r['channels']), True)
        a_first = r['channels'][1]['onsets'][0]
        b_first = r['channels'][3]['onsets'][0]
        self.assertEqual(b_first - a_first, 2400 + 300 - 100)             # authored arithmetic: offset plus marker position

    def test_authored_gain_is_applied_exactly_once(self):
        ph, dev, _ = started()
        ph.pump(40)
        peak = max(abs(v) for v in chans(dev)[0])
        once = scenario.AMPLITUDE * 10 ** (-6.0 / 20)
        self.assertAlmostEqual(peak, once, places=6)
        self.assertNotAlmostEqual(peak, once * 10 ** (-6.0 / 20), places=3)      # not twice
        self.assertNotAlmostEqual(peak, scenario.AMPLITUDE, places=3)           # not zero times

    def test_the_block_pump_writes_exactly_the_blocks_asked_for(self):
        ph, dev, _ = started()
        self.assertEqual(ph.pump(3), 3)
        self.assertEqual(dev.counters.frames_written, 3 * BLOCK)
        self.assertEqual(len(dev.captured), 3 * BLOCK * 4 * 4)
        self.assertEqual(ph.pump(0), 0)

    def test_an_out_of_range_sample_is_a_controlled_failure_not_clipped_output(self):
        ph, dev, _ = started()
        ph.pump(2)
        ph.pb.session.backend.render = lambda a, b: {1: [1.5] * (b - a)}
        ph.pump(1)
        self.assertEqual(ph.pb.engine.state, State.ERROR)
        self.assertTrue(any('ceiling' in f or 'range' in f for f in ph.stats.failures))        # refused, never clipped


class FailureAndSilence(unittest.TestCase):
    def test_device_loss_ends_the_cue_in_error_with_silence_unconfirmed_and_blocks_go(self):
        ph, dev, _ = started(O.FakeOutput(lost_at_write=5))
        ph.pump(20)
        eng = ph.pb.engine
        self.assertEqual(eng.state, State.ERROR)
        self.assertFalse(ph.silence_confirmed)
        self.assertEqual(eng.index, 0)                              # no advance after a failure
        eng.command('reset')
        self.assertFalse(ph.go().started)                           # unconfirmed silence prevents another GO
        self.assertFalse(ph.running)

    def test_reconnection_starts_no_audio_and_silence_is_confirmed_only_by_the_new_devices_own_answer(self):
        ph, dev, _ = started(O.FakeOutput(lost_at_write=5))
        ph.pump(20)
        new = O.FakeOutput()
        ph.device = new
        ph.open()                                                   # operator action; the device is back
        self.assertEqual((len(new.captured), ph.pb.engine.state), (0, State.ERROR))      # nothing started by reconnecting
        self.assertFalse(ph.silence_confirmed)
        self.assertTrue(ph.confirm_silence())                       # the device accepted a drop; the lifecycle accepts the late ack
        self.assertTrue(ph.silence_confirmed)
        ph.pb.engine.command('reset')
        self.assertEqual(ph.pb.engine.state, State.READY)
        self.assertEqual(len(new.captured), 0)                      # still no audio until an explicit GO
        self.assertTrue(ph.go().started)

    def test_a_duplicate_or_stale_confirmation_changes_nothing(self):
        ph, dev, _ = started(O.FakeOutput(underrun_at_write=4))
        ph.pump(20)
        self.assertTrue(ph.silence_confirmed)
        self.assertFalse(ph.pb.late_silence_ack())
        self.assertFalse(ph.confirm_silence())

    def test_an_underrun_is_a_controlled_whole_cue_failure_never_a_silent_resume(self):
        ph, dev, _ = started(O.FakeOutput(underrun_at_write=4))
        ph.pump(20)
        eng = ph.pb.engine
        self.assertEqual((eng.state, eng.index), (State.ERROR, 0))
        self.assertTrue(ph.silence_confirmed)                       # the device confirmed its drop
        self.assertEqual(dev.counters.underruns, 1)
        self.assertEqual(dev.counters.frames_written, 4 * BLOCK)    # no further frames after the failure
        self.assertTrue(ph.stats.failures[0].startswith('Underrun'))

    def test_a_stalled_write_is_an_error_not_a_hang(self):
        ph, dev, _ = started(O.FakeOutput(stall_at_write=2))
        ph.pump(10)
        self.assertEqual(ph.pb.engine.state, State.ERROR)
        self.assertEqual(dev.counters.stalls, 1)

    def test_a_failure_on_the_very_first_block_is_controlled(self):
        ph, dev, _ = rig(O.FakeOutput(lost_at_write=0))
        ph.open()
        ph.go()
        ph.pump(5)
        self.assertEqual(ph.pb.engine.state, State.ERROR)
        self.assertFalse(ph.silence_confirmed)

    def test_the_status_reading_losing_the_bound_device_fails_the_cue_and_reappearing_starts_nothing(self):
        ph, dev, _ = started()
        ph.pump(10)
        before = dev.counters.frames_written
        ph.pb.status = lambda: AudioStatus('unavailable', 'explicit', 'gone')
        ph.audio_changed()
        self.assertEqual(ph.pb.engine.state, State.ERROR)
        ph.pb.status = lambda: R.ready('experiment')
        ph.audio_changed()
        self.assertEqual(ph.pb.engine.state, State.ERROR)
        self.assertEqual(dev.counters.frames_written, before)

    def test_layer_failure_isolation_is_not_implemented_so_any_layer_failure_fails_the_whole_cue(self):
        self.assertFalse(PB.LAYER_ISOLATION_SUPPORTED)
        ph, dev, _ = started()
        ph.pump(5)
        ph.report_layer_failure('lb', 'asset read failed')
        self.assertEqual(ph.pb.engine.state, State.ERROR)
        self.assertFalse(ph.running)
        self.assertFalse(ph.diagnostics()['layer_isolation_supported'])

    def test_failure_reasons_are_bounded(self):
        ph, dev, _ = started()
        for i in range(100):
            ph.stats.fail(f'r{i}')
        self.assertEqual(len(ph.stats.failures), PB.PumpStats.MAX_FAILURES)


class StopReleaseAbort(unittest.TestCase):
    def test_stop_releases_through_the_authored_fade_then_arms_and_reports_the_queue_depth(self):
        ph, dev, mk = started(O.FakeOutput(queue_frames=300, drain_per_wait=100, capture_limit_frames=1 << 22))
        ph.pump(10)
        stop_at = ph.pb.session.now
        self.assertEqual(ph.stop(), 'release')
        self.assertEqual(ph.stats.stop_queue_frames, 300)           # sound already queued ahead of the STOP (the digital latency floor)
        ph.pump(20)
        self.assertTrue(ph.finish(1.0))                             # the engine hears 'released' only once the queue was read as empty
        self.assertEqual(ph.pb.engine.state, State.COMPLETE)       # the only cue: the set completes; nothing wraps
        c = chans(dev)
        tail = c[0][stop_at + RATE // 100:]                         # after the authored fade (10 ms) every sample is zero
        self.assertTrue(tail and all(v == 0.0 for v in tail))
        self.assertTrue(any(v != 0.0 for v in c[0][:stop_at]))

    def test_the_release_ramp_reaches_the_device_as_the_linear_reference_ramp_from_the_release_frame(self):
        ph, dev, _ = started()
        ph.pump(19)                                                 # the next marker pulse of the left channel of bus A starts at frame 4900
        ph.stop()
        rel = ph.pb.session.backend.runs['la'].release_at
        ph.pump(10)
        c0 = chans(dev)[0]
        fade = RATE // 100
        once = scenario.AMPLITUDE * 10 ** (-6.0 / 20)
        seen = 0
        for f in range(4900, 4924):
            want = once * (1 - (f - rel) / fade)
            self.assertAlmostEqual(c0[f], want, places=6, msg=f)
            seen += 1
        self.assertEqual(seen, 24)
        self.assertEqual(ph.pb.engine.state, State.COMPLETE)

    def test_pending_layers_are_cancelled_when_stop_owns_the_cue(self):
        ph, dev, _ = started()
        ph.pump(1)                                                  # layer B has an offset of 2400 frames and is still pending
        ph.stop()
        ph.pump(40)
        c = chans(dev)
        self.assertTrue(all(v == 0.0 for v in c[2] + c[3]))
        self.assertTrue(any(v != 0.0 for v in c[0]))

    def test_a_hard_abort_is_acknowledged_only_when_the_device_confirms_the_drop(self):
        ph, dev, _ = started()
        ph.pump(10)
        ph.stop()
        ph.stop()                                                   # the second STOP while stopping is the hard abort
        self.assertEqual((ph.pb.engine.state, ph.silence_confirmed), (State.READY, True))
        self.assertEqual(dev.counters.drops, 1)

    def test_an_abort_the_device_cannot_confirm_fails_unconfirmed_and_blocks_go(self):
        ph, dev, _ = started(O.FakeOutput(drop_fails=True))
        ph.pump(10)
        ph.stop()
        ph.stop()
        self.assertEqual(ph.pb.session.sched.state, 'aborting')
        ph.pb.advance(ph.pb.session.plan.abort_bound_frames + 10, collect=False)
        self.assertEqual(ph.pb.engine.state, State.ERROR)
        self.assertFalse(ph.silence_confirmed)
        ph.pb.engine.command('reset')
        self.assertFalse(ph.go().started)

    def test_stop_ordering_does_not_depend_on_the_pump(self):
        ph, dev, _ = started()
        ph.pump(3)
        ph.stop()
        self.assertEqual(ph.pb.session.sched.state, 'stopping')

    def test_a_finite_cue_completes_naturally_and_arms_without_starting_the_next(self):
        ph, dev, mk = started(cycles=3)
        gen = ph.pb.engine.generation
        while ph.running:
            ph.pump(64)
        self.assertEqual(ph.pb.engine.state, State.COMPLETE)
        self.assertEqual(ph.pb.engine.generation, gen)
        n = len(dev.captured)
        ph.pump(10)
        self.assertEqual(len(dev.captured), n)                      # nothing more is written once the cue is complete
        c = chans(dev)
        r = measure.analyse(c, RATE, BLOCK, scenario.expected_onsets(mk, ROUTE, len(c[0]), 3), 'digital', expected_frames=len(c[0]))
        self.assertTrue(r['all_conclusive_and_within_tolerance'])

    def test_go_is_refused_while_the_previous_instance_is_still_draining(self):
        ph, dev, _ = started(O.FakeOutput(queue_frames=300), cycles=2)
        while ph.pb.session.active:
            ph.pump(64)
        self.assertTrue(ph.pb.awaiting_executor)                    # the scheduler is exhausted; the device still holds 300 frames
        self.assertEqual(ph.pb.engine.state, State.PLAYING)         # NOT complete
        r = ph.go()
        self.assertFalse(r.started)
        self.assertIn('OUTPUT_STILL_DRAINING', r.reason)
        self.assertFalse(ph.finish(max_wait_s=0.02))                # the queue never reported empty; finish says so honestly
        self.assertNotEqual(ph.pb.engine.state, State.COMPLETE)
        self.assertFalse(ph.go().started)                           # the output failed: no GO until the operator re-opens it

    def test_repeated_go_and_stop_cycles_stay_consistent_and_bounded(self):
        ph, dev, _ = rig()
        ph.open()
        for i in range(8):
            if i:
                ph.pb.engine.command('reset')
            self.assertTrue(ph.go().started, i)
            ph.pump(12)
            ph.stop()
            while ph.running:
                ph.pump(8)
            self.assertTrue(ph.finish(max_wait_s=0.01))
            self.assertTrue(ph.silence_confirmed)
        self.assertLessEqual(len(ph.pb.log), 600)


class Resources(unittest.TestCase):
    def test_state_does_not_grow_with_playback_time(self):
        ph, dev, _ = started(O.FakeOutput(capture_limit_frames=1 << 23))
        ph.pump(200)
        a = (len(ph.pb.log), len(ph.pb._seams), len(ph.stats.failures), len(ph.pb.session.sched._heap))
        ph.pump(1500)
        b = (len(ph.pb.log), len(ph.pb._seams), len(ph.stats.failures), len(ph.pb.session.sched._heap))
        self.assertLessEqual(b[0], a[0] + 256)
        self.assertLessEqual(b[1], 256)
        self.assertLessEqual(b[3], a[3] + 4)

    def test_every_block_is_one_bounded_write(self):
        ph, dev, _ = started()
        sizes = set()
        orig = dev.write
        dev.write = lambda d: (sizes.add(len(d)), orig(d))[1]
        ph.pump(30)
        self.assertEqual(sizes, {BLOCK * 4 * 4})

    def test_oversize_blocks_and_queues_are_refused(self):
        plan, data, _ = scenario.two_bus_cue()
        for kw in (dict(block_frames=8), dict(block_frames=pcm.MAX_BLOCK_FRAMES + 1), dict(queue_blocks=0), dict(queue_blocks=99)):
            with self.assertRaises(ValueError):
                build_rig(O.FakeOutput(), **{**dict(block=BLOCK), **{('block' if k == 'block_frames' else 'queue_blocks'): v for k, v in kw.items()}})


@unittest.skipUnless(O.load_alsa(), 'libasound is not installed')
class NullPcmEndToEnd(unittest.TestCase):
    """The same executor through the real ctypes binding to ALSA's null PCM (unpaced): proves the wiring, not any timing."""

    def test_go_pump_stop_and_drop_confirmation_through_libasound(self):
        dev = O.AlsaOutput()
        ph, _ = build_rig(dev, rate=RATE, block=BLOCK, target='null')
        ph.open()
        self.assertTrue(ph.go().started)
        ph.pump(40)
        self.assertEqual(ph.stop(), 'release')
        while ph.running:
            ph.pump(8)
        self.assertTrue(ph.finish(0.1))
        ph.close()
        self.assertEqual(dev.counters.underruns, 0)


if __name__ == '__main__':
    unittest.main()
