"""R01 (second review): an underrun is not a successful drain.

Three kinds of evidence, kept apart and none of them physical:
  * FakeOutput            - simulated device (in memory);
  * fault-injected libasound (FakeLib)  - the ALSA binding's error handling, no device;
  * the REAL ALSA `null` PCM (skipped when libasound is absent) - null-device evidence, not paced in real time.
"""
import errno
import unittest

from cue.state import State
from experiments.physical_playback import output as O
from experiments.physical_playback import pcm
from experiments.physical_playback.runner import build_rig
from tests.test_physical_alsa_lifecycle import FakeLib, HAVE_ALSA

BLOCK = 256
XRUN, DRAINING, SETUP, DISCONNECTED = 4, 5, 1, 8


def rig(dev, cycles=3):
    ph, _ = build_rig(dev, rate=48000, block=BLOCK, cycles=cycles)
    ph.open()
    assert ph.go().started
    return ph


def until_scheduler_done(ph, limit=10000):
    n = 0
    while ph.pb.session.active and ph.running and n < limit:
        ph.pump(1)
        n += 1


def run_out(ph):
    while ph.running:
        ph.pump(8)


class DepthLib(FakeLib):
    """A libasound stand-in whose queue depth is scripted, so the end of the stream can be held pending."""
    depth = 512

    def snd_pcm_delay(self, h, v):
        v._obj.value = self.depth
        return self.delay_rc


class NormalDrain(unittest.TestCase):
    def test_a_normal_end_is_a_device_reported_drain_and_nothing_else(self):
        ph = rig(O.FakeOutput(queue_frames=512, drain_per_wait=128))
        run_out(ph)
        f = ph.end_facts()
        self.assertEqual(ph.pb.engine.state, State.COMPLETE)
        self.assertEqual((f['scheduler_exhausted'], f['final_block_submitted'], f['drain_started'], f['drained_by_device']), (True,) * 4)
        self.assertEqual((f['underrun_seen'], f['device_underruns_counted']), (False, 0))
        self.assertTrue(f['stop_confirmed_by_driver'] and f['termination_confirmed'] and f['played_out'])

    def test_the_drain_starts_right_after_the_final_block_not_at_some_later_poll(self):
        dev = O.FakeOutput(queue_frames=512, drain_per_wait=0)       # never finishes: the state is observable while it is pending
        ph = rig(dev)
        until_scheduler_done(ph)
        self.assertTrue(ph.stats.final_block_submitted)
        self.assertEqual(dev.state(), 'DRAINING')
        self.assertTrue(ph.pb.awaiting_executor)
        self.assertEqual(ph.pb.engine.state, State.PLAYING)          # the scheduler finishing is not the output finishing

    def test_the_fake_reports_a_dry_buffer_as_an_underrun_even_when_nothing_was_missed_by_the_cue(self):
        dev = O.FakeOutput(xrun_when_empty=True); dev.open(O.OpenParams('null', 48000, 4, 'S32_LE', 256, 1024))
        dev.write(pcm.interleave({}, 4, 256, 'S32_LE'))
        dev.wait_writable(0.0)                                       # the queue reached 0 on its own: the buffer ran dry
        with self.assertRaises(O.Underrun):
            dev.delay_frames()
        self.assertEqual(dev.counters.underruns, 1)


class UnderrunIsNotDrain(unittest.TestCase):
    def assert_failed_playback(self, ph, *, underruns=1):
        eng = ph.pb.engine
        self.assertEqual(eng.state, State.ERROR)
        self.assertTrue(ph.output_failed)
        f = ph.end_facts()
        self.assertTrue(f['underrun_seen'])
        self.assertEqual(f['device_underruns_counted'], underruns)
        self.assertFalse(f['played_out'])
        self.assertFalse(f['drained_by_device'])
        self.assertFalse(ph.go().started)                            # no automatic re-arm after a failure

    def test_the_reviewers_reproduction_an_xrun_while_completion_is_pending(self):
        lib = DepthLib(follow=True)
        dev = O.AlsaOutput(lib)
        ph, _ = build_rig(dev, rate=48000, block=BLOCK, cycles=3, target='null')
        ph.open()
        lib.depth = 0
        self.assertTrue(ph.go().started)
        lib.depth = 512
        until_scheduler_done(ph)
        self.assertTrue(ph.pb.awaiting_executor)
        lib.delay_rc, lib.st = -errno.EPIPE, XRUN                    # the driver now reports the buffer ran dry
        self.assertFalse(ph.finish())                                # BEFORE: True, COMPLETE, silence confirmed, 0 underruns
        self.assert_failed_playback(ph)
        self.assertEqual(ph.pb.engine.state, State.ERROR)

    def test_an_underrun_on_the_final_block_write(self):
        clean = rig(O.FakeOutput())
        run_out(clean)
        ph = rig(O.FakeOutput(underrun_at_write=clean.device.counters.writes - 1))
        run_out(ph)
        self.assert_failed_playback(ph)

    def test_an_underrun_found_when_the_drain_is_requested(self):
        ph = rig(O.FakeOutput(underrun_at_drain_start=True))
        run_out(ph)
        self.assert_failed_playback(ph)
        self.assertFalse(ph.end_facts()['drain_started'])

    def test_an_underrun_while_the_drain_is_in_progress(self):
        ph = rig(O.FakeOutput(queue_frames=512, drain_per_wait=64, underrun_while_draining=True))
        run_out(ph)
        self.assert_failed_playback(ph)
        self.assertTrue(ph.end_facts()['drain_started'])

    def test_an_underrun_reported_only_by_the_depth_query(self):
        ph = rig(O.FakeOutput(queue_frames=256, delay_underrun=True))
        run_out(ph)
        self.assert_failed_playback(ph)

    def test_a_failed_wait_is_a_failure_not_drain_evidence(self):
        ph = rig(O.FakeOutput(queue_frames=512, drain_per_wait=0, wait_fails='EIO'))
        run_out(ph)
        eng = ph.pb.engine
        self.assertEqual(eng.state, State.ERROR)
        self.assertFalse(ph.end_facts()['played_out'])
        self.assertFalse(ph.end_facts()['drained_by_device'])

    def test_a_drain_that_never_finishes_is_bounded_and_fails(self):
        ph = rig(O.FakeOutput(drain_never_finishes=True))
        ph.drain_timeout_s = 0.05
        run_out(ph)
        self.assertEqual(ph.pb.engine.state, State.ERROR)
        self.assertFalse(ph.end_facts()['drained_by_device'])
        self.assertIn('did not drain in time', ph.stats.failures[-1])

    def test_a_drain_the_device_refuses_is_a_failure(self):
        ph = rig(O.FakeOutput(drain_start_fails=True))
        run_out(ph)
        self.assertEqual(ph.pb.engine.state, State.ERROR)
        self.assertFalse(ph.end_facts()['played_out'])

    def test_a_device_that_reports_drained_but_still_holds_frames_is_contradictory(self):
        class Liar(O.FakeOutput):
            def drain_status(self):
                self._state = 'SETUP'
                return True
        ph = rig(Liar(queue_frames=512, drain_per_wait=0))
        run_out(ph)
        self.assertEqual(ph.pb.engine.state, State.ERROR)
        self.assertIn('still reads 512', ph.stats.failures[-1])


class FailureThenDrop(unittest.TestCase):
    def test_a_successful_drop_after_a_failure_confirms_termination_but_never_the_playback(self):
        ph = rig(O.FakeOutput(underrun_at_drain_start=True))
        run_out(ph)
        eng, f = ph.pb.engine, ph.end_facts()
        self.assertEqual(eng.state, State.ERROR)                     # the engine stays in ERROR
        self.assertTrue(f['termination_confirmed'])                  # the driver confirmed the stream stopped (device drop)
        self.assertTrue(ph.silence_confirmed)
        self.assertFalse(f['played_out'])                            # ... which does not make the playback successful
        self.assertFalse(f['drained_by_device'])

    def test_a_failed_drop_after_a_failure_leaves_termination_unconfirmed(self):
        ph = rig(O.FakeOutput(underrun_at_drain_start=True, drop_fails=True))
        run_out(ph)
        f = ph.end_facts()
        self.assertEqual(ph.pb.engine.state, State.ERROR)
        self.assertFalse(f['termination_confirmed'])
        self.assertTrue(ph.pb.engine.termination_unconfirmed)
        self.assertFalse(ph.go().started)

    def test_device_loss_during_the_drain_leaves_silence_owed(self):
        lib = DepthLib(follow=True, drop=-errno.ENODEV)
        dev = O.AlsaOutput(lib)
        ph, _ = build_rig(dev, rate=48000, block=BLOCK, cycles=3, target='null')
        ph.open()
        lib.depth = 0
        ph.go()
        lib.depth = 512
        until_scheduler_done(ph)
        lib.st = DISCONNECTED
        self.assertFalse(ph.finish())
        self.assertEqual(ph.pb.engine.state, State.ERROR)
        self.assertTrue(ph.pb.engine.termination_unconfirmed)
        self.assertFalse(ph.end_facts()['termination_confirmed'])

    def test_unknown_queue_depth_never_admits_a_new_go(self):
        dev = O.FakeOutput(delay_unknown=True)
        ph, _ = build_rig(dev, rate=48000, block=BLOCK, cycles=3)
        ph.open()
        self.assertIn('QUEUE_UNKNOWN', ph.go().reason)


class CountedOnce(unittest.TestCase):
    def test_one_xrun_observed_by_every_operation_is_one_underrun(self):
        lib = FakeLib(writes=[-errno.EPIPE], wait=-errno.EPIPE, delay=-errno.EPIPE, state=XRUN, drain=-errno.EPIPE)
        d = O.AlsaOutput(lib)
        d.open(O.OpenParams('null', 48000, 4, 'S32_LE', 256, 1024))
        for op in (lambda: d.write(pcm.interleave({}, 4, 256, 'S32_LE')), lambda: d.wait_writable(0.0), d.delay_frames, d.start_drain):
            with self.assertRaises(O.Underrun):
                op()
        self.assertEqual(d.counters.underruns, 1)
        lib.prepare_rc, lib.follow = 0, True
        self.assertTrue(d.prepare())                                 # a new execution starts a new event window ...
        lib.writes = [-errno.EPIPE]
        with self.assertRaises(O.Underrun):
            d.write(pcm.interleave({}, 4, 256, 'S32_LE'))
        self.assertEqual(d.counters.underruns, 2)                    # ... so a SECOND xrun is a second underrun

    def test_a_failed_wait_is_never_a_quiet_false(self):
        for rc, exc in ((-errno.EPIPE, O.Underrun), (-errno.ENODEV, O.DeviceLost), (-errno.EINVAL, O.OutputError)):
            d = O.AlsaOutput(FakeLib(wait=rc))
            d.open(O.OpenParams('null', 48000, 4, 'S32_LE', 256, 1024))
            with self.assertRaises(exc):
                d.wait_writable(0.0)
        d = O.AlsaOutput(FakeLib(wait=0))
        d.open(O.OpenParams('null', 48000, 4, 'S32_LE', 256, 1024))
        self.assertFalse(d.wait_writable(0.0))                       # a plain timeout is False, not an error

    def test_a_failed_delay_query_is_unknown_and_a_lost_device_is_an_error(self):
        d = O.AlsaOutput(FakeLib(delay=-errno.EINVAL))
        d.open(O.OpenParams('null', 48000, 4, 'S32_LE', 256, 1024))
        self.assertIsNone(d.delay_frames())
        d = O.AlsaOutput(FakeLib(delay=-errno.ENODEV))
        d.open(O.OpenParams('null', 48000, 4, 'S32_LE', 256, 1024))
        with self.assertRaises(O.DeviceLost):
            d.delay_frames()

    def test_drain_status_states(self):
        def dev(state, **kw):
            d = O.AlsaOutput(FakeLib(state=state, **kw))
            d.open(O.OpenParams('null', 48000, 4, 'S32_LE', 256, 1024))
            return d
        d = dev(DRAINING, drain=-errno.EAGAIN)
        d.start_drain()
        self.assertFalse(d.drain_status())                           # EAGAIN: the drain is under way
        d = dev(SETUP)
        d.start_drain()
        self.assertTrue(d.drain_status())
        d = dev(XRUN, drain=-errno.EPIPE)
        with self.assertRaises(O.Underrun):
            d.start_drain()
        d = dev(XRUN)
        with self.assertRaises(O.Underrun):
            d.start_drain()                                           # accepted, but the stream is already dry
        d = dev(DISCONNECTED, drain=-errno.EAGAIN)
        d.start_drain()
        with self.assertRaises(O.DeviceLost):
            d.drain_status()
        d = dev(2)
        with self.assertRaises(O.StreamState):
            d.drain_status()                                          # no drain was started: PREPARED is not "drained"


class PlayBlocksEvidence(unittest.TestCase):
    def blocks(self, n=4):
        return [pcm.interleave({}, 4, 256, 'S32_LE')] * n

    def test_a_complete_signal_needs_every_frame_a_finished_drain_and_a_confirmed_stop(self):
        dev = O.FakeOutput(queue_frames=512, drain_per_wait=128); dev.open(O.OpenParams('null', 48000, 4, 'S32_LE', 256, 1024))
        r = O.play_blocks(dev, self.blocks(), expected_frames=1024)
        self.assertTrue(r['completed'])
        self.assertEqual((r['frames'], r['submitted_all'], r['drain_started'], r['drained'], r['underrun'], r['stopped']), (1024, True, True, True, False, True))

    def test_every_failure_mode_is_a_distinct_not_completed_step(self):
        cases = {
            'underrun at drain': dict(underrun_at_drain_start=True),
            'underrun while draining': dict(queue_frames=512, drain_per_wait=64, underrun_while_draining=True),
            'drain refused': dict(drain_start_fails=True),
            'never drains': dict(drain_never_finishes=True),
            'failed wait': dict(queue_frames=512, wait_fails='EIO'),
            'underrun at write': dict(underrun_at_write=2),
            'device lost': dict(lost_at_write=2),
        }
        for name, faults in cases.items():
            dev = O.FakeOutput(**faults); dev.open(O.OpenParams('null', 48000, 4, 'S32_LE', 256, 1024))
            r = O.play_blocks(dev, self.blocks(), drain_timeout_s=0.05, expected_frames=1024)
            self.assertFalse(r['completed'], name)
            self.assertFalse(r['drained'], name)
            self.assertIsNotNone(r['error'], name)

    def test_a_failed_drain_with_a_successful_drop_is_stopped_but_not_completed(self):
        dev = O.FakeOutput(drain_never_finishes=True); dev.open(O.OpenParams('null', 48000, 4, 'S32_LE', 256, 1024))
        r = O.play_blocks(dev, self.blocks(), drain_timeout_s=0.05, expected_frames=1024)
        self.assertTrue(r['stopped'])
        self.assertFalse(r['drained'])
        self.assertFalse(r['completed'])

    def test_a_truncated_signal_is_not_completed(self):
        dev = O.FakeOutput(); dev.open(O.OpenParams('null', 48000, 4, 'S32_LE', 256, 1024))
        r = O.play_blocks(dev, self.blocks(2), expected_frames=1024)
        self.assertFalse(r['submitted_all'])
        self.assertFalse(r['completed'])

    def test_an_underrun_is_flagged_as_such(self):
        dev = O.FakeOutput(underrun_at_drain_start=True); dev.open(O.OpenParams('null', 48000, 4, 'S32_LE', 256, 1024))
        r = O.play_blocks(dev, self.blocks(), expected_frames=1024)
        self.assertTrue(r['underrun'])
        self.assertEqual(dev.counters.underruns, 1)


@unittest.skipUnless(HAVE_ALSA, 'libasound is not available')
class OnTheRealAlsaNullPcm(unittest.TestCase):
    """The real ALSA `null` PCM: null-device evidence only (it is not paced in real time and has no queue to underrun)."""

    def test_a_normal_finite_cue_ends_through_a_device_drain(self):
        dev = O.AlsaOutput()
        ph, _ = build_rig(dev, rate=48000, block=BLOCK, cycles=3, target='null')
        ph.open()
        self.assertTrue(ph.go().started)
        run_out(ph)
        f = ph.end_facts()
        self.assertEqual(ph.pb.engine.state, State.COMPLETE)
        self.assertTrue(f['drain_started'] and f['drained_by_device'] and f['played_out'])
        self.assertEqual(f['device_underruns_counted'], 0)
        ph.close()

    def test_a_signal_through_play_blocks_completes_and_the_stream_is_reusable(self):
        dev = O.AlsaOutput()
        dev.open(O.OpenParams('null', 48000, 4, 'S32_LE', 256, 1024))
        blocks = [pcm.interleave({}, 4, 256, 'S32_LE')] * 4
        for _ in range(2):                                           # prepare -> write -> drain -> stop, twice
            r = O.play_blocks(dev, blocks, expected_frames=1024)
            self.assertTrue(r['completed'], r)
        dev.close()

    def test_the_stream_state_after_a_drain_and_after_a_drop(self):
        dev = O.AlsaOutput()
        dev.open(O.OpenParams('null', 48000, 4, 'S32_LE', 256, 1024))
        self.assertTrue(dev.prepare())
        dev.write(pcm.interleave({}, 4, 256, 'S32_LE'))
        dev.start_drain()
        self.assertTrue(dev.drain_status())
        self.assertEqual(dev.state(), 'SETUP')
        self.assertTrue(dev.drop())
        dev.close()


if __name__ == '__main__':
    unittest.main()
