"""F05 (scratch containment on RESOLVED paths) and F06 (declared signal and experiment limits). Temporary fixture directories only."""
import contextlib
import io
import json
import math
import os
import tempfile
import unittest
from unittest import mock

from experiments.physical_playback import __main__ as CLI
from experiments.physical_playback import limits, mapping, output as O, pcm, safety, scenario, signals
from experiments.physical_playback.runner import build_rig


class Dirs(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.real = os.path.realpath(self.tmp.name)
        self.protected = os.path.join(self.real, 'protected')
        self.scratch = os.path.join(self.real, 'scratch')
        os.makedirs(self.protected)
        os.makedirs(self.scratch)


class ScratchContainment(Dirs):
    def test_the_review_reproduction_a_symlink_inside_scratch_into_a_protected_directory_is_refused(self):
        os.symlink(self.protected, os.path.join(self.scratch, 'link'))
        with self.assertRaises(safety.Refused) as cm:
            safety.check_scratch(os.path.join(self.scratch, 'link', 'x.json'), self.scratch)
        self.assertIn('outside the scratch root', str(cm.exception))
        self.assertEqual(os.listdir(self.protected), [])

    def test_a_link_that_stays_inside_the_root_is_allowed_and_resolved(self):
        os.makedirs(os.path.join(self.scratch, 'real'))
        os.symlink(os.path.join(self.scratch, 'real'), os.path.join(self.scratch, 'link'))
        self.assertEqual(safety.check_scratch(os.path.join(self.scratch, 'link', 'x.json'), self.scratch), os.path.join(self.scratch, 'real', 'x.json'))

    def test_dot_dot_traversal_out_of_the_root_is_refused(self):
        with self.assertRaises(safety.Refused):
            safety.check_scratch(os.path.join(self.scratch, '..', 'protected', 'x.json'), self.scratch)

    def test_a_final_symlink_even_a_dangling_one_is_never_followed_or_replaced(self):
        os.symlink(os.path.join(self.protected, 'target.json'), os.path.join(self.scratch, 'x.json'))      # dangling
        with self.assertRaises(safety.Refused):
            safety.check_scratch(os.path.join(self.scratch, 'x.json'), self.scratch)
        with self.assertRaises(safety.Refused):
            safety.write_exclusive(os.path.join(self.scratch, 'x.json'), 'x', self.scratch)
        self.assertEqual(os.listdir(self.protected), [])

    def test_a_race_that_plants_a_link_between_check_and_write_is_not_followed(self):
        dest = os.path.join(self.scratch, 'x.json')
        real_check = safety.check_scratch
        def planted(path, root):
            r = real_check(path, root)
            os.symlink(os.path.join(self.protected, 'victim.json'), dest)       # appears after the check
            return r
        with mock.patch.object(safety, 'check_scratch', planted):
            with self.assertRaises(OSError):
                safety.write_exclusive(dest, 'x', self.scratch)
        self.assertEqual(os.listdir(self.protected), [])

    def test_writes_are_exclusive_and_never_overwrite(self):
        p = os.path.join(self.scratch, 'a.json')
        safety.write_exclusive(p, 'one', self.scratch)
        with self.assertRaises(safety.Refused):
            safety.write_exclusive(p, 'two', self.scratch)
        with open(p) as f:
            self.assertEqual(f.read(), 'one')
        self.assertEqual(os.stat(p).st_mode & 0o777, 0o600)

    def test_the_root_must_be_named_explicit_existing_owned_and_not_protected(self):
        for bad in (None, '', os.path.join(self.real, 'missing'), '/etc', '/usr/share', '/', '/proc', os.path.expanduser('~')):
            with self.assertRaises(safety.Refused, msg=repr(bad)):
                safety.resolve_root(bad)

    def test_a_root_that_resolves_into_a_protected_location_through_a_link_is_refused(self):
        os.symlink('/etc', os.path.join(self.real, 'etc-link'))
        with self.assertRaises(safety.Refused):
            safety.resolve_root(os.path.join(self.real, 'etc-link'))

    def test_inputs_must_live_inside_the_root_after_resolution(self):
        inside = os.path.join(self.scratch, 'in.wav'); open(inside, 'w').close()
        outside = os.path.join(self.protected, 'out.wav'); open(outside, 'w').close()
        os.symlink(outside, os.path.join(self.scratch, 'sneaky.wav'))
        self.assertEqual(safety.check_existing(inside, self.scratch), inside)
        for bad in (outside, os.path.join(self.scratch, 'sneaky.wav'), os.path.join(self.scratch, 'nope.wav'), self.scratch):
            with self.assertRaises(safety.Refused, msg=bad):
                safety.check_existing(bad, self.scratch)

    def test_an_oversized_result_is_refused_before_writing(self):
        with mock.patch.object(safety, 'MAX_RESULT_BYTES', 10):
            with self.assertRaises(safety.Refused):
                safety.write_exclusive(os.path.join(self.scratch, 'big.json'), 'x' * 11, self.scratch)
        self.assertEqual(os.listdir(self.scratch), [])

    def test_free_space_is_checked_before_a_long_recording(self):
        self.assertIn('free_bytes', safety.check_free_space(self.scratch, 1024))
        with self.assertRaises(safety.Refused):
            safety.check_free_space(self.scratch, 1 << 60)


class CliDestinationsAreValidatedFirst(Dirs):
    def run_cli(self, *argv):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            rc = CLI.main(['--scratch-root', self.scratch, *argv])
        return rc, out.getvalue(), err.getvalue()

    def test_a_bad_destination_stops_play_test_before_any_device_is_created(self):
        os.symlink(self.protected, os.path.join(self.scratch, 'link'))
        made = mock.Mock(side_effect=AssertionError('the device must not be created'))
        with mock.patch.object(CLI, 'make_device', made):
            rc, _, err = self.run_cli('play-test', '--device', 'null', '--fake', '--out', os.path.join(self.scratch, 'link', 'r.json'))
        self.assertEqual(rc, 1)
        made.assert_not_called()

    def test_every_result_writing_command_needs_a_scratch_root_for_out(self):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            rc = CLI.main(['soak', '--seconds', '0.5', '--out', os.path.join(self.scratch, 'r.json')])
        self.assertEqual(rc, 1)
        self.assertIn('scratch', err.getvalue())

    def test_a_bad_destination_stops_soak_and_bench_before_the_computation(self):
        os.symlink(self.protected, os.path.join(self.scratch, 'link'))
        bad = os.path.join(self.scratch, 'link', 'r.json')
        for cmd in (['soak', '--seconds', '3000'], ['bench', '--seconds', '30']):
            rc, *_ = self.run_cli(*cmd, '--out', bad)
            self.assertEqual(rc, 1)

    def test_scratch_check_reports_the_free_space_for_a_recording(self):
        rc, out, _ = self.run_cli('scratch-check', '--record-seconds', '3600', '--channels', '4')
        self.assertEqual(rc, 0)
        self.assertEqual(json.loads(out)['recording']['needed_bytes'], 3600 * 48000 * 4 * 4)
        small = os.statvfs_result((4096, 4096, 1000, 100, 100, 0, 0, 0, 0, 255))      # a 400 KiB volume
        with mock.patch.object(os, 'statvfs', return_value=small):
            rc, _, err = self.run_cli('scratch-check', '--record-seconds', '3600', '--channels', '4')
        self.assertEqual(rc, 1)
        self.assertIn('free', err)

    def test_a_real_discover_result_lands_inside_the_root_only(self):
        proc = os.path.join(self.real, 'proc'); os.makedirs(proc)
        sysd = os.path.join(self.real, 'sys'); os.makedirs(sysd)
        out = os.path.join(self.scratch, 'd.json')
        with contextlib.redirect_stdout(io.StringIO()):
            rc = CLI.main(['--proc', proc, '--sys', sysd, '--scratch-root', self.scratch, 'discover', '--out', out])
        self.assertEqual(rc, 0)
        self.assertEqual(os.listdir(self.scratch), ['d.json'])


# ---- F06 ---------------------------------------------------------------------------------------------------------------------
class SignalCeiling(unittest.TestCase):
    CEILING = 10 ** (signals.MAX_LEVEL_DBFS / 20)

    def test_the_two_bus_marker_cue_peaks_below_the_declared_ceiling_post_gain_on_every_channel(self):
        dev = O.FakeOutput(capture_limit_frames=1 << 22)
        ph, _ = build_rig(dev, rate=48000, block=256)
        ph.open(); self.assertTrue(ph.go().started)
        ph.pump(400)
        for ch in pcm.deinterleave(bytes(dev.captured), 4, 'S32_LE'):
            self.assertLessEqual(max(map(abs, ch)), self.CEILING)
        self.assertLessEqual(ph.stats.peak_dbfs, signals.MAX_LEVEL_DBFS)
        self.assertGreater(ph.stats.peak_dbfs, -60)                       # and the markers are still plainly detectable
        ph.shutdown()

    def test_the_actual_level_is_explicit_in_the_diagnostics(self):
        dev = O.FakeOutput(capture_limit_frames=1 << 22)
        ph, _ = build_rig(dev, rate=48000, block=256)
        ph.open(); ph.go(); ph.pump(60)
        self.assertEqual(ph.diagnostics()['level_ceiling_dbfs'], signals.MAX_LEVEL_DBFS)
        self.assertIsNotNone(ph.diagnostics()['pump']['peak_dbfs'])
        ph.shutdown()

    def test_a_cue_above_the_ceiling_is_refused_before_audio_never_clipped(self):
        from unittest import mock as m
        with m.patch.object(scenario, 'AMPLITUDE', 0.4):
            ph, _ = build_rig(O.FakeOutput(), rate=48000, block=256)
            ph.open()
            r = ph.go()
        self.assertFalse(r.started)
        self.assertIn('LEVEL_CEILING', r.reason)
        self.assertEqual(ph.device.counters.writes, 0)

    def test_gains_that_combine_on_a_channel_are_checked_after_summing(self):
        ph, _ = build_rig(O.FakeOutput(), rate=48000, block=256)
        ph.open()
        plan = ph.pb.plans['v6-two-bus']
        worst = ph.worst_case_dbfs(plan, dict(ph.pb.profiles['experiment'].bus_map))
        self.assertLessEqual(worst, signals.MAX_LEVEL_DBFS)

    def test_a_ceiling_above_the_experimental_one_cannot_be_configured(self):
        from experiments.physical_playback.playback import PhysicalPlayback
        ph, _ = build_rig(O.FakeOutput(), rate=48000, block=256)
        with self.assertRaises(ValueError):
            PhysicalPlayback(ph.pb, ph.device, ph.params, level_ceiling_dbfs=-6.0)
        with self.assertRaises(ValueError):
            PhysicalPlayback(ph.pb, ph.device, ph.params, level_ceiling_dbfs=float('nan'))

    def test_the_identity_signals_never_exceed_the_ceiling(self):
        for ch in range(1, 9):
            x = signals.identity_signal(ch, 48000, signals.MAX_LEVEL_DBFS)
            self.assertLessEqual(max(map(abs, x)), self.CEILING * (1 + 1e-12))
        with self.assertRaises(signals.SignalRefused):
            signals.identity_signal(1, 48000, -19.9)


class Ns:
    def __init__(self, **kw):
        self.__dict__.update(dict(channels=4, rate=48000, period=256, buffer=1024, format='S32_LE', seconds=2.0, cycles=1, scenario='start-stop', level=-40.0, out=None))
        self.__dict__.update(kw)


class Limits(unittest.TestCase):
    def refused(self, fn, *a):
        with self.assertRaises(safety.Refused):
            fn(*a)

    def test_non_finite_zero_negative_and_oversized_numbers_are_refused(self):
        for v in (float('nan'), float('inf'), -1.0, 0.0, limits.MAX_PLAY_SECONDS + 1, True, '3', None):
            self.refused(limits.play_plan, Ns(seconds=v))
        for v in (0, -1, limits.MAX_CYCLES + 1, 1.5, True):
            self.refused(limits.play_plan, Ns(cycles=v))

    def test_stream_parameters_are_bounded(self):
        for k, bad in (('channels', (0, -1, pcm.MAX_CHANNELS + 1, 2.0)), ('rate', (0, 100, limits.MAX_RATE + 1)), ('period', (0, 8, O.MAX_PERIOD_FRAMES + 1)),
                       ('buffer', (0, 100, O.MAX_BUFFER_FRAMES + 1)), ('format', ('S24_3LE', ''))):
            for v in bad:
                self.refused(limits.play_plan, Ns(**{k: v}))

    def test_total_sounding_time_is_bounded_and_reported(self):
        plan = limits.play_plan(Ns(seconds=10.0, cycles=3))
        self.assertAlmostEqual(plan['total_sounding_s'], 3 * 10.5)
        self.refused(limits.play_plan, Ns(seconds=3000.0, cycles=3))
        limits.play_plan(Ns(seconds=3000.0, cycles=2))                      # the required long physical run fits

    def test_the_sixty_minute_investigation_fits(self):
        limits.play_plan(Ns(seconds=3600.0, cycles=1))
        limits.check_soak(3600.0)

    def test_mapping_level_and_duration(self):
        plan = mapping.build_plan(4, (('A', (1, 2)), ('B', (3, 4))))
        info = limits.mapping_plan(Ns(level=-40.0), plan)
        self.assertAlmostEqual(info['total_sounding_s'], sum(signals.duration_s(c) for c in (1, 2, 3, 4)) + limits.SILENCE_STEP_S)
        for v in (-19.0, 0.0, float('nan'), float('inf'), True):
            self.refused(limits.mapping_plan, Ns(level=v), plan)
        limits.mapping_plan(Ns(level=-20.0), plan)                            # exactly the ceiling is allowed

    def test_soak_bench_and_expected_bounds(self):
        for fn, hi in ((limits.check_soak, limits.MAX_SOAK_SECONDS), (limits.check_bench, limits.MAX_BENCH_SECONDS)):
            for v in (0, -1, float('nan'), float('inf'), hi + 1):
                self.refused(fn, v)
            fn(hi)
        for k, v in (('seconds', limits.MAX_EXPECTED_SECONDS + 1), ('rate', 1), ('period', 1)):
            self.refused(limits.check_expected, Ns(offset_frames=None, **{k: v}))
        self.refused(limits.check_expected, Ns(offset_frames=-1))

    def test_an_oversized_input_json_is_refused(self):
        with tempfile.TemporaryDirectory() as t:
            p = os.path.join(t, 'x.json')
            with open(p, 'w') as f:
                f.write('{}')
            with mock.patch.object(limits, 'MAX_JSON_INPUT_BYTES', 1):
                self.refused(limits.read_json, p)

    def test_cli_refuses_before_any_device_is_opened(self):
        made = mock.Mock(side_effect=AssertionError('device created'))
        for argv in (['play-test', '--device', 'null', '--fake', '--seconds', 'nan'], ['play-test', '--device', 'null', '--fake', '--cycles', '1000'],
                     ['play-test', '--device', 'null', '--fake', '--rate', '1'], ['play-test', '--device', 'null', '--fake', '--seconds', '3600', '--cycles', '99'],
                     ['mapping-run', '--device', 'null', '--fake', '--level', '-10', '--out', '/nonexistent/x']):
            out, err = io.StringIO(), io.StringIO()
            with mock.patch.object(CLI, 'make_device', made), contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                self.assertEqual(CLI.main(argv), 1, argv)
        made.assert_not_called()

    def test_the_operator_is_told_the_total_sounding_time_before_the_step_that_needs_confirmation(self):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            CLI.main(['play-test', '--device', 'null', '--fake', '--seconds', '1', '--cycles', '2'])
        self.assertIn('INTENDED SOUNDING', err.getvalue())
        self.assertIn('2 cycle(s)', err.getvalue())
        self.assertIn('3.0 s in total', err.getvalue())


if __name__ == '__main__':
    unittest.main()
