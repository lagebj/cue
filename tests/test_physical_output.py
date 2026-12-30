"""The experimental output boundary: parameter refusal, the fake device's fault injection (SIMULATED) and the ctypes ALSA binding against
ALSA's `null` PCM (null-device evidence: it proves the binding and error mapping, nothing about timing or any interface)."""
import unittest

from experiments.physical_playback import output as O
from experiments.physical_playback import pcm

P = O.OpenParams('null', 48000, 4, 'S32_LE', 256, 1024)
BLOCK = pcm.interleave({}, 4, 256, 'S32_LE')


class ParameterGuard(unittest.TestCase):
    def test_only_explicit_hw_style_targets_are_allowed(self):
        for t in ('default', 'pulse', 'sysdefault:CARD=x', 'hw:0,0', 'dmix', 'plughw:CARD=x', '', None, 'hw:CARD=x,DEV=0;rm', 'hw:CARD=x y,DEV=0'):
            with self.assertRaises(O.DeviceUnavailable, msg=repr(t)):
                O.check_params(O.OpenParams(t, 48000, 4, 'S32_LE', 256, 1024))
        for t in ('null', 'hw:CARD=iD4,DEV=0', 'plughw:CARD=UMC1820,DEV=0'):
            O.check_params(O.OpenParams(t, 48000, 4, 'S32_LE', 256, 1024))

    def test_sizes_are_bounded(self):
        for kw in (dict(period_frames=8), dict(period_frames=O.MAX_PERIOD_FRAMES + 1), dict(buffer_frames=100), dict(buffer_frames=O.MAX_BUFFER_FRAMES + 1),
                   dict(channels=0), dict(channels=pcm.MAX_CHANNELS + 1), dict(rate=100), dict(fmt='S24_3LE')):
            with self.assertRaises(O.DeviceUnavailable, msg=kw):
                O.check_params(O.OpenParams('null', **{**dict(rate=48000, channels=4, fmt='S32_LE', period_frames=256, buffer_frames=1024), **kw}))

    def test_a_different_grant_is_refused_never_converted(self):
        for g in (O.Granted(44100, 4, 'S32_LE', 256, 1024), O.Granted(48000, 2, 'S32_LE', 256, 1024), O.Granted(48000, 4, 'S16_LE', 256, 1024)):
            with self.assertRaises(O.ParametersMismatch):
                O.verify_granted(P, g)
        O.verify_granted(P, O.Granted(48000, 4, 'S32_LE', 255, 1024))      # a different period is allowed; the sound format is not negotiable


class Fake(unittest.TestCase):
    def test_faults_map_to_the_error_classes(self):
        d = O.FakeOutput(open_fails='busy')
        with self.assertRaises(O.DeviceUnavailable):
            d.open(P)
        d = O.FakeOutput(underrun_at_write=1)
        d.open(P)
        d.write(BLOCK)
        with self.assertRaises(O.Underrun):
            d.write(BLOCK)
        self.assertEqual(d.counters.underruns, 1)
        d = O.FakeOutput(lost_at_write=0)
        d.open(P)
        with self.assertRaises(O.DeviceLost):
            d.write(BLOCK)
        with self.assertRaises(O.DeviceLost):                  # once lost, always lost: no silent resurrection
            d.write(BLOCK)
        self.assertFalse(d.drop())
        self.assertIsNone(d.delay_frames())
        d = O.FakeOutput(stall_at_write=0)
        d.open(P)
        with self.assertRaises(O.WriteStalled):
            d.write(BLOCK)

    def test_capture_is_bounded(self):
        d = O.FakeOutput(capture_limit_frames=512)
        d.open(P)
        d.write(BLOCK)
        d.write(BLOCK)
        with self.assertRaises(O.OutputError):
            d.write(BLOCK)

    def test_drop_is_confirmed_only_when_the_device_says_so(self):
        d = O.FakeOutput(queue_frames=300)
        d.open(P)
        self.assertTrue(d.drop())
        self.assertEqual(d.delay_frames(), 0)
        self.assertFalse(O.FakeOutput(drop_fails=True).drop())

    def test_diagnostics_are_counters_not_lists(self):
        d = O.FakeOutput()
        d.open(P)
        for _ in range(50):
            d.write(BLOCK)
        self.assertTrue(all(isinstance(v, (int, float, str)) for v in d.diagnostics().values()))


@unittest.skipUnless(O.load_alsa(), 'libasound is not installed')
class AlsaNullDevice(unittest.TestCase):
    """The real ctypes binding against ALSA's null PCM. It accepts everything immediately and never paces: no timing conclusion."""

    def test_open_write_delay_drop_close(self):
        d = O.AlsaOutput()
        g = d.open(P)
        O.verify_granted(P, g)
        self.assertEqual(d.write(BLOCK), 256)
        self.assertIsNotNone(d.delay_frames())
        self.assertTrue(d.drop())
        self.assertEqual(d.counters.frames_written, 256)
        d.close()

    def test_a_nonexistent_card_is_unavailable_and_nothing_else_is_tried(self):
        d = O.AlsaOutput()
        with self.assertRaises(O.DeviceUnavailable):
            d.open(O.OpenParams('hw:CARD=DoesNotExist,DEV=0', 48000, 4, 'S32_LE', 256, 1024))
        self.assertIsNone(d.pcm_handle)

    def test_a_default_device_name_is_refused_before_libasound_is_called(self):
        d = O.AlsaOutput()
        with self.assertRaises(O.DeviceUnavailable):
            d.open(O.OpenParams('default', 48000, 4, 'S32_LE', 256, 1024))
        self.assertIsNone(d.pcm_handle)

    def test_a_short_write_loop_is_bounded(self):
        d = O.AlsaOutput()
        d.open(P)
        for _ in range(200):
            d.write(BLOCK)
        self.assertEqual(d.counters.frames_written, 200 * 256)
        d.close()


if __name__ == '__main__':
    unittest.main()
