"""F02: ALSA stream lifecycle and bounded writes. Fault-injected libasound stand-ins plus the REAL ALSA `null` PCM (skipped when libasound
is absent). Neither is physical interface evidence; the ALSA null PCM does not even pace in real time."""
import contextlib
import ctypes
import errno
import io
import json
import os
import tempfile
import time
import unittest
from unittest import mock

from experiments.physical_playback import __main__ as CLI
from experiments.physical_playback import output as O
from experiments.physical_playback import pcm, safety

HAVE_ALSA = O.load_alsa() is not None
P = O.OpenParams('null', 48000, 4, 'S32_LE', 256, 1024)
BLOCK = pcm.interleave({}, 4, 256, 'S32_LE')


class FakeLib:
    """Just enough of libasound for AlsaOutput, with scripted write results. Arguments arrive as ctypes objects."""
    def __init__(self, writes=(), wait=1, delay=0, state=2, drop=0, prepare=0, follow=False, drain=0):
        self.follow, self.drain_rc = follow, drain
        self.writes, self.wait_rc, self.delay_rc, self.st, self.drop_rc, self.prepare_rc = list(writes), wait, delay, state, drop, prepare
        self.calls = []

    def snd_pcm_open(self, h, name, mode, flags):
        h._obj.value = 1
        return 0

    def snd_pcm_set_params(self, *a):
        return 0

    def snd_pcm_hw_params_malloc(self, hp):
        hp._obj.value = 2
        return 0

    def snd_pcm_hw_params_free(self, hp): pass
    def snd_pcm_hw_params_current(self, h, hp): return 0

    def snd_pcm_hw_params_get_rate(self, hp, v, d):
        v._obj.value = 48000
        return 0

    def snd_pcm_hw_params_get_channels(self, hp, v):
        v._obj.value = 4
        return 0

    def snd_pcm_hw_params_get_format(self, hp, v):
        v._obj.value = 10
        return 0

    def snd_pcm_hw_params_get_period_size(self, hp, v, d):
        v._obj.value = 256
        return 0

    def snd_pcm_hw_params_get_buffer_size(self, hp, v):
        v._obj.value = 1024
        return 0

    def snd_pcm_writei(self, h, buf, n):
        self.calls.append(('writei', n))
        r = self.writes.pop(0) if self.writes else n
        return n if r == 'all' else r

    def snd_pcm_wait(self, h, ms):
        self.calls.append(('wait', ms))
        return self.wait_rc

    def snd_pcm_delay(self, h, v):
        v._obj.value = 0
        return self.delay_rc

    def snd_pcm_state(self, h): return self.st
    def snd_pcm_drop(self, h):
        if self.drop_rc >= 0 and self.follow:
            self.st = 1
        return self.drop_rc

    def snd_pcm_drain(self, h):
        self.calls.append(('drain',))
        if self.drain_rc >= 0 and self.follow:
            self.st = 5
        return self.drain_rc

    def snd_pcm_prepare(self, h):
        if self.prepare_rc >= 0 and self.follow:
            self.st = 2
        return self.prepare_rc
    def snd_pcm_close(self, h): return 0
    def snd_strerror(self, n): return b'fake error'


def opened(lib, **kw):
    d = O.AlsaOutput(lib, **kw)
    d.open(P)
    return d


class BoundedWrites(unittest.TestCase):
    def test_a_partial_write_continues_until_the_whole_block_is_written(self):
        lib = FakeLib(writes=[10, 100, 'all'])
        d = opened(lib)
        self.assertEqual(d.write(BLOCK), 256)
        self.assertEqual([c for c in lib.calls if c[0] == 'writei'], [('writei', 256), ('writei', 246), ('writei', 146)])

    def test_zero_frames_written_is_not_progress_and_ends_in_a_bounded_stall_error(self):
        lib = FakeLib(writes=[0] * 100000)
        d = opened(lib, stall_s=0.05, total_s=5.0)
        t0 = time.monotonic()
        with self.assertRaises(O.WriteStalled):
            d.write(BLOCK)
        self.assertLess(time.monotonic() - t0, 1.0)                   # never refreshes the deadline: bounded by the STALL timeout
        self.assertEqual(d.counters.stalls, 1)

    def test_persistent_eagain_is_a_bounded_stall_error(self):
        lib = FakeLib(writes=[-errno.EAGAIN] * 100000, wait=0)
        d = opened(lib, stall_s=0.05, total_s=5.0)
        t0 = time.monotonic()
        with self.assertRaises(O.WriteStalled):
            d.write(BLOCK)
        self.assertLess(time.monotonic() - t0, 1.0)

    def test_a_trickle_of_one_frame_per_call_is_bounded_by_the_total_deadline(self):
        class Slow(FakeLib):
            def snd_pcm_writei(self, h, buf, n):
                time.sleep(0.01)
                return 1
        d = opened(Slow(), stall_s=5.0, total_s=0.05)
        t0 = time.monotonic()
        with self.assertRaises(O.WriteStalled):
            d.write(BLOCK)
        self.assertLess(time.monotonic() - t0, 1.0)

    def test_a_failing_wait_is_reported_not_retried_forever(self):
        lib = FakeLib(writes=[-errno.EAGAIN] * 100, wait=-errno.EIO)
        d = opened(lib, stall_s=5.0, total_s=5.0)
        with self.assertRaises(O.DeviceLost):
            d.write(BLOCK)
        self.assertEqual(len([c for c in lib.calls if c[0] == 'wait']), 1)

    def test_underrun_device_loss_and_a_stream_in_the_wrong_state_are_distinct_errors(self):
        for rc, exc in ((-errno.EPIPE, O.Underrun), (-errno.ENODEV, O.DeviceLost), (-errno.EBADFD, O.StreamState), (-errno.EINVAL, O.OutputError)):
            d = opened(FakeLib(writes=[rc]))
            with self.assertRaises(exc):
                d.write(BLOCK)

    def test_an_unreadable_queue_depth_is_unknown_never_zero(self):
        d = opened(FakeLib(delay=-errno.EINVAL))
        self.assertIsNone(d.delay_frames())
        d = opened(FakeLib(delay=-errno.EPIPE, state=4))           # an xrun: the buffer ran dry. That is an UNDERRUN, not an empty queue
        with self.assertRaises(O.Underrun):
            d.delay_frames()
        self.assertEqual(d.counters.underruns, 1)

    def test_a_drop_the_driver_refuses_is_not_a_stop(self):
        self.assertFalse(opened(FakeLib(drop=-errno.EIO)).drop())
        self.assertTrue(opened(FakeLib(state=1)).drop())             # SETUP: the stream is stopped
        self.assertFalse(opened(FakeLib(state=3)).drop())            # still RUNNING after a 'successful' drop: not confirmed

    def test_a_failed_prepare_is_reported(self):
        self.assertFalse(opened(FakeLib(prepare=-errno.EIO)).prepare())


class PlayBlocksWithFaults(unittest.TestCase):
    def test_a_stalled_signal_is_reported_and_the_stream_is_dropped(self):
        d = opened(FakeLib(writes=[0] * 200000, state=1, follow=True), stall_s=0.02, total_s=1.0)
        r = O.play_blocks(d, [BLOCK, BLOCK])
        self.assertIn('WriteStalled', r['error'])
        self.assertTrue(r['stopped'])

    def test_ctrl_c_drops_the_stream_records_it_and_propagates(self):
        dev = O.FakeOutput(); dev.open(P)
        def blocks():
            yield BLOCK
            raise KeyboardInterrupt
        with self.assertRaises(KeyboardInterrupt):
            O.play_blocks(dev, blocks())
        self.assertEqual(dev.counters.drops, 1)

    def test_a_queue_that_never_empties_is_not_reported_drained(self):
        dev = O.FakeOutput(queue_frames=256); dev.open(P)
        r = O.play_blocks(dev, [BLOCK], drain_timeout_s=0.05)
        self.assertFalse(r['drained'])
        self.assertFalse(r['completed'])
        self.assertTrue(r['stopped'])                                # the drop confirmed a stop; the signal still did not complete

    def test_the_drain_verdict_is_the_devices_report_not_a_depth_reading(self):
        dev = O.FakeOutput(delay_unknown=True); dev.open(P)          # an unreadable depth is never read as empty ...
        self.assertIsNone(dev.delay_frames())
        r = O.play_blocks(dev, [BLOCK], drain_timeout_s=0.05)        # ... and the drain is the device's own report
        self.assertTrue(r['drained'])
        dev = O.FakeOutput(drain_never_finishes=True); dev.open(P)
        r = O.play_blocks(dev, [BLOCK], drain_timeout_s=0.05)
        self.assertFalse(r['drained'])
        self.assertIn('did not finish draining', r['error'])

    def test_a_signal_is_played_to_its_end_not_truncated_by_the_drop(self):
        dev = O.FakeOutput(queue_frames=512, drain_per_wait=128); dev.open(P)
        r = O.play_blocks(dev, [BLOCK] * 4)
        self.assertTrue(r['drained'])
        self.assertEqual(r['frames'], 1024)


@unittest.skipUnless(HAVE_ALSA, 'libasound is not available')
class OnAlsaNull(unittest.TestCase):
    """The REAL ALSA null PCM through ctypes: the stream lifecycle the fake cannot prove. Not paced in real time."""
    def test_the_review_reproduction_a_write_after_a_drop_is_refused_until_the_stream_is_prepared(self):
        d = O.AlsaOutput()
        d.open(P)
        d.write(BLOCK)
        self.assertTrue(d.drop())
        self.assertEqual(d.state(), 'SETUP')
        with self.assertRaises(O.StreamState):
            d.write(BLOCK)
        self.assertTrue(d.prepare())
        self.assertEqual(d.state(), 'PREPARED')
        self.assertEqual(d.write(BLOCK), 256)
        d.close()

    def test_many_consecutive_signals_each_drain_stop_and_prepare(self):
        d = O.AlsaOutput()
        d.open(P)
        for _ in range(5):
            r = O.play_blocks(d, [BLOCK] * 3)
            self.assertEqual((r['frames'], r['drained'], r['stopped'], r['error']), (768, True, True, None))
        d.close()

    def test_a_hard_abort_mid_stream_then_a_clean_new_execution(self):
        d = O.AlsaOutput()
        d.open(P)
        d.prepare()
        d.write(BLOCK)
        self.assertTrue(d.drop())
        self.assertTrue(d.prepare())
        self.assertEqual(d.write(BLOCK), 256)
        d.close()

    def test_the_granted_parameters_are_read_back_and_labelled(self):
        d = O.AlsaOutput()
        g = d.open(P)
        self.assertEqual((g.rate, g.channels, g.fmt, g.source), (48000, 4, 'S32_LE', 'queried'))
        self.assertIsNotNone(g.period_frames)
        self.assertFalse(g.hardware_properties)                      # null is a plugin: it says nothing about hardware
        O.verify_granted(P, g)
        d.close()

    def test_consecutive_play_test_cycles_through_the_cli(self):
        with tempfile.TemporaryDirectory() as t:
            out, err = io.StringIO(), io.StringIO()
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                rc = CLI.main(['--scratch-root', t, 'play-test', '--device', 'null', '--scenario', 'start-stop', '--seconds', '0.05', '--cycles', '3'])
            self.assertEqual(rc, 0, err.getvalue())
            d = json.loads(out.getvalue())
            self.assertEqual([c['go'] for c in d['cycles']], ['started'] * 3)
            self.assertEqual([c['engine_state'] for c in d['cycles']], ['complete'] * 3)
            self.assertIsNone(d['unexpected_failure'])
            self.assertEqual(d['evidence'], 'null-device (ALSA null PCM, not paced)')

    def test_natural_completion_and_hard_abort_cycles_on_the_null_pcm(self):
        for sc in ('natural', 'abort'):
            with tempfile.TemporaryDirectory() as t:
                out, err = io.StringIO(), io.StringIO()
                with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                    rc = CLI.main(['--scratch-root', t, 'play-test', '--device', 'null', '--scenario', sc, '--seconds', '0.05', '--cycles', '2'])
                self.assertEqual(rc, 0, (sc, err.getvalue(), out.getvalue()[-600:]))

    def test_consecutive_mapping_signals_play_to_their_end_on_the_null_pcm(self):
        with tempfile.TemporaryDirectory() as t:
            answers = []
            for _ in range(5):                                           # four channels and the silence step: confirm, then the jacks heard
                answers += ['SOUND', 'OUT']
            jacks = iter(['J1', 'J2', 'J3', 'J4', ''])
            def fake_input(prompt=''):
                if 'type SOUND' in prompt:
                    return 'SOUND'
                if 'which output jacks' in prompt:
                    return next(jacks)
                return 'monitor switch off, phones muted'
            out, err = io.StringIO(), io.StringIO()
            with mock.patch('builtins.input', fake_input), contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                rc = CLI.main(['--scratch-root', t, 'mapping-run', '--device', 'null', '--out', os.path.join(t, 'r.json'), '--level', '-40'])
            self.assertEqual(rc, 0, err.getvalue())
            with open(os.path.join(t, 'r.json')) as f:
                rec = json.load(f)
            self.assertEqual({k: (v['drained'], v['stopped'], v['error']) for k, v in rec['steps_played'].items()},
                             {str(i): (True, True, None) for i in range(5)})
            self.assertEqual(rec['status'], 'operator-observed-candidate')


class UnexpectedFailureIsVisibleAndStops(unittest.TestCase):
    def run_cli(self, dev, *extra):
        with tempfile.TemporaryDirectory() as t:
            out, err = io.StringIO(), io.StringIO()
            with mock.patch.object(CLI, 'make_device', lambda a: dev), contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                try:
                    rc = CLI.main(['--scratch-root', t, 'play-test', '--device', 'null', '--fake', '--seconds', '0.2', *extra])
                except KeyboardInterrupt:
                    rc = 'raised'
            return rc, out.getvalue(), err.getvalue()

    def test_an_unexpected_stall_is_nonzero_stops_further_cycles_and_stays_in_the_result(self):
        rc, out, _ = self.run_cli(O.FakeOutput(stall_at_write=20), '--cycles', '3')
        d = json.loads(out)
        self.assertEqual(rc, 1)
        self.assertIsNotNone(d['unexpected_failure'])
        self.assertEqual(len(d['cycles']), 1)                              # the remaining cycles were not run
        self.assertEqual(d['final']['engine_state'], 'error')

    def test_a_device_whose_stop_fails_leaves_silence_owed_and_is_nonzero(self):
        rc, out, _ = self.run_cli(O.FakeOutput(drop_fails=True), '--cycles', '2')
        d = json.loads(out)
        self.assertEqual(rc, 1)
        self.assertFalse(d['final']['silence_confirmed'])
        self.assertEqual(len(d['cycles']), 1)

    def test_ctrl_c_requests_termination_records_the_acknowledgement_and_closes_the_stream(self):
        class Interrupting(O.FakeOutput):
            def write(self, data):
                if self.counters.writes == 10:
                    raise KeyboardInterrupt
                return super().write(data)
        dev = Interrupting()
        rc, out, _ = self.run_cli(dev, '--cycles', '2')
        d = json.loads(out)
        self.assertEqual(rc, 130)
        self.assertTrue(d['interrupted'])
        self.assertTrue(d['shutdown']['closed'])
        self.assertTrue(d['shutdown']['termination_requested'])
        self.assertTrue(d['shutdown']['silence_confirmed'])               # the fake's own drop answered
        self.assertFalse(dev.opened)

    def test_a_successful_run_after_all_that_exits_zero(self):
        rc, out, _ = self.run_cli(O.FakeOutput(), '--cycles', '2')
        self.assertEqual(rc, 0)
        self.assertEqual(len(json.loads(out)['cycles']), 2)


if __name__ == '__main__':
    unittest.main()
