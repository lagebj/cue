"""The operator tool's safety rules: silent by default, explicit arming, scratch-only results, no default device. SIMULATED trees; no sound."""
import contextlib
import io
import json
import os
import tempfile
import unittest
import wave
from array import array
from types import SimpleNamespace

from experiments.physical_playback import __main__ as CLI
from experiments.physical_playback import safety
from tests import physrig as F


def run(*argv):
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        rc = CLI.main(list(argv))
    return rc, out.getvalue(), err.getvalue()


class Rig(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.proc, self.sys = F.tree(self.tmp.name)
        self.scratch = os.path.join(self.tmp.name, 'scratch')
        os.makedirs(self.scratch)

    def base(self):
        return ['--proc', self.proc, '--sys', self.sys, '--scratch-root', self.scratch]


class SilentByDefault(Rig):
    def test_discover_prints_a_snapshot_and_changes_nothing(self):
        F.card(self.tmp.name, 0, 'Four', '1234:abcd', serial='S1')
        before = sorted(os.listdir(self.tmp.name))
        rc, out, _ = run(*self.base(), 'discover')
        self.assertEqual(rc, 0)
        d = json.loads(out)
        self.assertEqual(d['cards'][0]['card_id'], 'Four')
        self.assertEqual(d['schema'], 'cue-v6-discovery/1')
        self.assertEqual(sorted(os.listdir(self.tmp.name)), before)

    def test_mapping_plan_is_text_only_and_carries_the_safety_text(self):
        rc, out, _ = run('mapping-plan', '--channels', '4')
        self.assertEqual(rc, 0)
        self.assertIn('FOH', out)
        self.assertIn('MINIMUM', out)
        self.assertIn('stream channel 4', out)

    def test_compare_reports_identity_differences(self):
        F.card(self.tmp.name, 0, 'Four', '1234:abcd', serial='S1')
        a = os.path.join(self.scratch, 'a.json')
        run(*self.base(), 'discover', '--out', a)
        self.assertEqual(run('compare', a, a)[1], '')

    def test_mapping_evaluate_exit_status_follows_the_verdict(self):
        good = os.path.join(self.scratch, 'g.json')
        bad = os.path.join(self.scratch, 'b.json')
        for path, obs in ((good, {'0': ['A'], '1': ['B'], '2': ['C'], '3': ['D'], '4': []}), (bad, {'0': ['A', 'B'], '1': ['B'], '2': ['C'], '3': ['D'], '4': []})):
            with open(path, 'w') as f:
                json.dump({'observed': obs, 'hardware_mixer_note': 'monitor mix off'}, f)
        self.assertEqual(run('mapping-evaluate', good)[0], 0)
        rc, out, _ = run('mapping-evaluate', bad)
        self.assertEqual(rc, 2)
        self.assertIn('MIRRORED', out)

    def test_play_test_on_the_null_device_makes_no_sound_and_needs_no_arming(self):
        rc, out, _ = run('play-test', '--device', 'null', '--fake', '--scenario', 'start-stop', '--cycles', '1')
        self.assertEqual(rc, 0)
        d = json.loads(out)
        self.assertEqual(d['evidence'], 'simulated (fake device)')
        self.assertTrue(d['cycles'][0]['alignment_digital']['all_conclusive_and_within_tolerance'])
        self.assertEqual(d['cycles'][0]['alignment_digital']['evidence_class'], 'digital')

    def test_the_fault_scenarios_report_failure_and_silence_honestly(self):
        rc, out, _ = run('play-test', '--device', 'null', '--fake', '--scenario', 'device-loss')
        d, c = json.loads(out), json.loads(out)['cycles'][0]
        self.assertEqual((c['engine_state'], c['silence_confirmed']), ('error', False))
        self.assertTrue(d['fault_injection']['as_defined'])             # the EXPECTED failure was validated, so the exit status is 0
        self.assertEqual(rc, 0)
        rc, out, _ = run('play-test', '--device', 'null', '--fake', '--scenario', 'underrun')
        d = json.loads(out)
        self.assertEqual((d['cycles'][0]['engine_state'], d['cycles'][0]['silence_confirmed']), ('error', True))
        self.assertEqual(rc, 0)

    def test_bench_labels_its_environment(self):
        d = json.loads(run('bench', '--seconds', '0.5')[1])
        self.assertIn('NOT an OptiPlex', d['environment'])
        self.assertGreater(d['realtime_factor_cpu'], 0)

    def test_analyse_reads_a_capture_and_requires_a_declared_evidence_class(self):
        cap, exp = os.path.join(self.scratch, 'c.wav'), os.path.join(self.scratch, 'e.json')
        x = [0.0] * 12000
        for i in (200, 5000):
            for j in range(i, i + 24):
                x[j] = 0.5
        with wave.open(cap, 'wb') as w:
            w.setnchannels(2); w.setsampwidth(2); w.setframerate(48000)
            data = array('h', [int(v * 32767) for v in x])
            inter = array('h', [0] * (2 * len(x)))
            inter[0::2], inter[1::2] = data, data
            w.writeframes(inter.tobytes())
        with open(exp, 'w') as f:
            json.dump({'schema': 'cue-v6-expected/2', 'expected': {'1': [150, 4950], '2': [150, 4950]}, 'rate': 48000, 'frames': 6000, 'stream_channels': 2, 'block_frames': 256}, f)
        rc, out, _ = run(*self.base(), 'analyse', cap, exp, '--evidence-class', 'loopback', '--offset-frames', '50')
        self.assertEqual(rc, 0)
        d = json.loads(out)
        self.assertTrue(d['all_conclusive_and_within_tolerance'])
        self.assertTrue(d['absolute_assessed'])
        rc, out, _ = run(*self.base(), 'analyse', cap, exp, '--evidence-class', 'loopback', '--offset-frames', '2000')     # a wrong stated offset
        self.assertEqual(rc, 2)
        with self.assertRaises(SystemExit):
            run(*self.base(), 'analyse', cap, exp)


class Arming(Rig):
    def test_a_real_device_is_refused_without_the_operator_flag(self):
        for cmd in (['mapping-run', '--out', os.path.join(self.scratch, 'r.json')], ['play-test']):
            rc, _, err = run(*self.base(), *cmd, '--device', 'hw:CARD=Four,DEV=0')
            self.assertEqual(rc, 1)
            self.assertIn('--operator-armed', err)

    def test_even_when_armed_a_non_interactive_session_never_sounds(self):
        rc, _, err = run(*self.base(), 'play-test', '--device', 'hw:CARD=Four,DEV=0', '--operator-armed')
        self.assertEqual(rc, 1)
        self.assertIn('interactive terminal', err)

    def test_every_sounding_step_needs_the_exact_typed_word(self):
        for ans, ok in (('SOUND', True), ('sound', False), ('', False), ('yes', False), ('SOUND now', False)):
            self.assertEqual(safety.confirm_each('x', lambda p: ans), ok)

    def test_a_default_or_unnamed_device_is_not_accepted(self):
        for dev in ('default', 'pulse', 'hw:0,0', ''):
            rc, _, err = run(*self.base(), 'play-test', '--device', dev, '--operator-armed')
            self.assertEqual(rc, 1, dev)

    def test_open_refuses_an_absent_a_busy_and_an_ambiguous_device_before_touching_alsa(self):
        F.card(self.tmp.name, 0, 'Busy', '5678:ef01', in_use=True)
        F.card(self.tmp.name, 1, 'Twin', '1234:abcd', path='usb-0000:00:14.0-2')
        F.card(self.tmp.name, 2, 'Twin_1', '1234:abcd', path='usb-0000:00:14.0-3')
        ns = lambda dev, **k: SimpleNamespace(device=dev, proc=self.proc, sys=self.sys, expect_usb_path=k.get('path'), expect_serial=None,
                                              fake=False, format='S32_LE', period=256, buffer=1024)
        for dev, why in (('hw:CARD=Gone,DEV=0', 'not present'), ('hw:CARD=Busy,DEV=0', 'OPEN'), ('hw:CARD=Twin,DEV=0', 'shares its model')):
            with self.assertRaises(safety.Refused) as cm:
                CLI._open(ns(dev), 4, 48000)
            self.assertIn(why, str(cm.exception))


class ScratchOnly(Rig):
    def test_results_never_go_into_managed_or_system_locations(self):
        for p in ('/var/lib/cue/x.json', '/etc/cue/x.json', '/opt/cue/x.json', '/media/usb/x.json', '/mnt/x', '/srv/x', '/boot/x', '/var/lib/cue'):
            with self.assertRaises(safety.Refused, msg=p):
                safety.check_scratch(p, self.scratch)

    def test_an_existing_file_is_never_overwritten_and_a_missing_directory_is_refused(self):
        p = os.path.join(self.scratch, 'x.json')
        open(p, 'w').close()
        with self.assertRaises(safety.Refused):
            safety.check_scratch(p, self.scratch)
        with self.assertRaises(safety.Refused):
            safety.check_scratch(os.path.join(self.scratch, 'no', 'such', 'x.json'), self.scratch)
        want = os.path.join(os.path.realpath(self.scratch), 'new.json')
        self.assertEqual(safety.check_scratch(os.path.join(self.scratch, 'new.json'), self.scratch), want)

    def test_the_cli_reports_a_refused_output_path_without_writing(self):
        rc, _, err = run(*self.base(), 'discover', '--out', '/var/lib/cue/leak.json')
        self.assertEqual(rc, 1)
        self.assertTrue('scratch' in err)
        self.assertFalse(os.path.exists('/var/lib/cue/leak.json'))


if __name__ == '__main__':
    unittest.main()


class ExpectedAndFaults(Rig):
    def test_the_expected_file_is_authored_arithmetic_and_feeds_analyse(self):
        out = os.path.join(self.scratch, 'e.json')
        self.assertEqual(run(*self.base(), 'expected', '--seconds', '2', '--out', out)[0], 0)
        with open(out) as f:
            d = json.load(f)
        self.assertEqual(d['expected']['1'][:2], [100, 4900])
        self.assertEqual(d['expected']['3'][0], 2700)
        self.assertEqual((d['rate'], d['frames'], d['stream_channels']), (48000, 96000, 4))      # bound to rate, duration and layout

    def test_fault_injection_scenarios_are_refused_on_a_real_device(self):
        for sc in ('underrun', 'device-loss'):
            rc, _, err = run(*self.base(), 'play-test', '--device', 'hw:CARD=Four,DEV=0', '--operator-armed', '--scenario', sc)
            self.assertEqual(rc, 1)
            self.assertIn('fake device', err)
