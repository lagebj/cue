"""F01: scheduler completion is not device completion. FAKE-device evidence only (no sound, no hardware)."""
import unittest

from cue.state import State
from experiments.physical_playback import output as O
from experiments.physical_playback.runner import build_rig

BLOCK = 256


def go(dev, cycles=3, **kw):
    ph, mk = build_rig(dev, rate=48000, block=BLOCK, cycles=cycles, **kw)
    ph.open()
    assert ph.go().started
    return ph


def run_scheduler(ph, limit=10000):
    n = 0
    while ph.pb.session.active and ph.running and n < limit:
        ph.pump(1)
        n += 1


class FinalBlockFailure(unittest.TestCase):
    def test_a_failure_on_the_last_block_is_an_error_not_a_completion(self):
        # discover the write count of a clean run, then lose the device exactly on the final block
        clean = go(O.FakeOutput())
        run_scheduler(clean)
        last = clean.device.counters.writes - 1
        ph = go(O.FakeOutput(lost_at_write=last, drop_fails=True))
        while ph.running:
            ph.pump(8)
        eng = ph.pb.engine
        self.assertEqual(eng.state, State.ERROR)
        self.assertTrue(ph.output_failed)
        self.assertFalse(ph.silence_confirmed)
        self.assertTrue(eng.termination_unconfirmed)
        self.assertFalse(ph.go().started)

    def test_the_reproduction_from_the_review(self):
        ph = go(O.FakeOutput(lost_at_write=65, drop_fails=True))
        while ph.running:
            ph.pump(8)
        self.assertEqual(ph.pb.engine.state, State.ERROR)
        self.assertFalse(ph.silence_confirmed)

    def test_a_failed_final_block_with_a_working_drop_confirms_silence_only_through_the_device(self):
        clean = go(O.FakeOutput())
        run_scheduler(clean)
        ph = go(O.FakeOutput(underrun_at_write=clean.device.counters.writes - 1))
        while ph.running:
            ph.pump(8)
        self.assertEqual(ph.pb.engine.state, State.ERROR)
        self.assertTrue(ph.silence_confirmed)                      # the device itself reported the drop
        self.assertFalse(ph.pb.engine.termination_unconfirmed)


class NaturalCompletion(unittest.TestCase):
    def test_completion_waits_for_the_queue_to_drain(self):
        ph = go(O.FakeOutput(queue_frames=512, drain_per_wait=128))
        run_scheduler(ph)
        self.assertTrue(ph.pb.awaiting_executor)
        self.assertEqual(ph.pb.engine.state, State.PLAYING)        # scheduler exhausted, final block submitted: NOT complete
        self.assertTrue(ph.draining())
        self.assertTrue(ph.finish(1.0))
        self.assertEqual(ph.pb.engine.state, State.COMPLETE)
        self.assertTrue(ph.silence_confirmed)
        self.assertFalse(ph.draining())

    def test_a_queue_that_never_drains_is_a_failure_not_a_completion(self):
        ph = go(O.FakeOutput(queue_frames=256, drop_fails=True))
        run_scheduler(ph)
        self.assertFalse(ph.finish(0.05))
        self.assertNotEqual(ph.pb.engine.state, State.COMPLETE)
        self.assertFalse(ph.silence_confirmed)                     # the drop failed too: silence is owed, never presumed
        self.assertTrue(ph.pb.engine.termination_unconfirmed)

    def test_an_unknown_queue_depth_is_not_an_empty_queue(self):
        dev = O.FakeOutput(delay_unknown=True)
        ph, _ = build_rig(dev, rate=48000, block=BLOCK, cycles=3)
        ph.open()
        r = ph.go()
        self.assertFalse(r.started)                                 # an unreadable depth never admits a new GO
        self.assertIn('QUEUE_UNKNOWN', r.reason)
        dev.delay_unknown = False
        self.assertTrue(ph.go().started)
        dev.delay_unknown = True                                    # the depth becomes unreadable mid-run
        run_scheduler(ph)
        self.assertTrue(ph.draining())                              # unknown is never empty ...
        self.assertTrue(ph.finish(0.5))                             # ... but the END is the device's own drain report, recorded with the unknown depth
        self.assertEqual(ph.timeline['queue_after_drain'], 'unknown')

    def test_a_failed_drop_after_an_empty_queue_does_not_complete_or_confirm(self):
        ph = go(O.FakeOutput(drop_fails=True))
        run_scheduler(ph)
        self.assertFalse(ph.finish(0.05))
        self.assertNotEqual(ph.pb.engine.state, State.COMPLETE)
        self.assertFalse(ph.silence_confirmed)

    def test_go_is_refused_until_the_end_is_acknowledged_then_allowed(self):
        ph = go(O.FakeOutput(queue_frames=300, drain_per_wait=100))
        run_scheduler(ph)
        r = ph.go()
        self.assertFalse(r.started)
        self.assertIn('STILL_DRAINING', r.reason)
        self.assertTrue(ph.finish(1.0))
        ph.pb.command('reset')                                      # the operator's RESET re-arms the same cue
        self.assertTrue(ph.go().started)

    def test_the_final_acknowledgement_is_generation_owned_and_not_repeatable(self):
        ph = go(O.FakeOutput())
        run_scheduler(ph)
        gen = ph.pb.engine.generation
        self.assertFalse(ph.pb.acknowledge_completion(gen + 7))    # a stale generation changes nothing
        self.assertEqual(ph.pb.engine.state, State.PLAYING)
        self.assertTrue(ph.finish(1.0))
        self.assertFalse(ph.pb.acknowledge_completion(gen))        # duplicate
        self.assertEqual(ph.pb.engine.state, State.COMPLETE)

    def test_a_late_acknowledgement_for_an_old_instance_cannot_complete_a_new_one(self):
        ph = go(O.FakeOutput())
        run_scheduler(ph)
        old = ph.pb.engine.generation
        ph.finish(1.0)
        ph.pb.command('reset')
        self.assertTrue(ph.go().started)
        self.assertFalse(ph.pb.acknowledge_completion(old))
        self.assertEqual(ph.pb.engine.state, State.PLAYING)


class StopAndRelease(unittest.TestCase):
    def test_release_completes_only_after_the_queue_drained(self):
        ph = go(O.FakeOutput(queue_frames=300, drain_per_wait=100), cycles=None)
        ph.pump(10)
        self.assertEqual(ph.stop(), 'release')
        run_scheduler(ph)
        self.assertEqual(ph.pb.engine.state, State.STOPPING)       # the ramp was rendered; the device has not yet drained
        self.assertTrue(ph.finish(1.0))
        self.assertEqual(ph.pb.engine.state, State.COMPLETE)

    def test_a_failure_while_the_release_drains_is_an_error(self):
        ph = go(O.FakeOutput(queue_frames=300, drain_per_wait=0, drop_fails=True), cycles=None)
        ph.pump(10)
        ph.stop()
        run_scheduler(ph)
        self.assertFalse(ph.finish(0.05))
        self.assertEqual(ph.pb.engine.state, State.ERROR)
        self.assertFalse(ph.silence_confirmed)

    def test_stop_while_the_output_is_only_draining_needs_a_confirmed_drop(self):
        ph = go(O.FakeOutput(queue_frames=300, drain_per_wait=0, drop_fails=True))
        run_scheduler(ph)
        ph.stop()
        self.assertNotEqual(ph.pb.engine.state, State.COMPLETE)
        self.assertFalse(ph.silence_confirmed)
        self.assertFalse(ph.go().started)

    def test_stop_while_draining_with_a_working_drop_ends_it(self):
        ph = go(O.FakeOutput(queue_frames=300, drain_per_wait=0))
        run_scheduler(ph)
        ph.stop()
        self.assertEqual(ph.pb.engine.state, State.COMPLETE)
        self.assertTrue(ph.silence_confirmed)


class ExceptionBoundary(unittest.TestCase):
    def test_a_rendering_exception_reaches_the_controlled_failure(self):
        ph = go(O.FakeOutput(), cycles=None)
        ph.pump(2)
        def boom(a, b):
            raise RuntimeError('render exploded')
        ph.pb.session.backend.render = boom
        ph.pump(1)
        self.assertEqual(ph.pb.engine.state, State.ERROR)
        self.assertTrue(ph.output_failed)

    def test_a_conversion_exception_reaches_the_controlled_failure(self):
        ph = go(O.FakeOutput(), cycles=None)
        ph.pump(2)
        ph.granted = O.Granted(48000, 4, 'S99', 256, 1024)
        ph.pump(1)
        self.assertEqual(ph.pb.engine.state, State.ERROR)

    def test_an_unexpected_output_exception_reaches_the_controlled_failure(self):
        dev = O.FakeOutput()
        ph = go(dev, cycles=None)
        ph.pump(2)
        def boom(data):
            raise MemoryError('x')
        dev.write = boom
        ph.pump(1)
        self.assertEqual(ph.pb.engine.state, State.ERROR)


class LayerFailureAfterScheduling(unittest.TestCase):
    def test_a_layer_failure_reported_while_awaiting_the_device_is_a_failure(self):
        ph = go(O.FakeOutput(queue_frames=300, drain_per_wait=0, drop_fails=True))
        run_scheduler(ph)
        self.assertTrue(ph.report_layer_failure('lb', 'read failed'))
        self.assertEqual(ph.pb.engine.state, State.ERROR)
        self.assertFalse(ph.silence_confirmed)


if __name__ == '__main__':
    unittest.main()
