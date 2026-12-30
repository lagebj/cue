"""F03: a real two-bus run is bound to the device, endpoint, access path and stream that a routing record was observed on.
Integrated CLI tests on synthetic /proc/asound trees and fault-injected FAKE devices. SIMULATED evidence: nothing here touches hardware."""
import contextlib
import io
import json
import os
import tempfile
import unittest
from unittest import mock

from experiments.physical_playback import __main__ as CLI
from experiments.physical_playback import output as O
from experiments.physical_playback import safety
from tests import physrig as F

TARGET = 'hw:CARD=Four,DEV=0'
GOOD = dict(rate=48000, channels=4, fmt='S32_LE', period_frames=256, buffer_frames=1024, source='queried', access='hw', hardware_properties=True)


def granted(**kw):
    return O.Granted(**{**GOOD, **kw})


class Rig(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.proc, self.sys = F.tree(self.tmp.name)
        F.card(self.tmp.name, 0, 'Four', '1234:abcd', serial='S1', channels=4)
        self.scratch = os.path.join(self.tmp.name, 'scratch')
        os.makedirs(self.scratch)
        self.dev = None

    def cli(self, *argv, grant=None, dev=None, jacks=('J1', 'J2', 'J3', 'J4', ''), note='monitor mix off; phones muted', attest='SETTINGS UNCHANGED'):
        out, err = io.StringIO(), io.StringIO()
        it = iter(jacks)
        def fake_input(prompt=''):
            if 'type SOUND' in prompt:
                return 'SOUND'
            if 'ATTEST' in prompt:
                return attest
            if 'which output jacks' in prompt:
                return next(it)
            return note
        device = dev or O.FakeOutput(grant=grant or granted())
        self.dev = device
        with mock.patch.object(CLI, 'make_device', lambda a: device), mock.patch.object(safety, 'require_arming', lambda *a: None), \
                mock.patch('builtins.input', fake_input), contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            rc = CLI.main(['--proc', self.proc, '--sys', self.sys, '--scratch-root', self.scratch, *argv])
        return rc, out.getvalue(), err.getvalue()

    def make_record(self, name='rec.json', target=TARGET, rate=48000, jacks=('J1', 'J2', 'J3', 'J4', ''), note='monitor mix off; phones muted', grant=None):
        path = os.path.join(self.scratch, name)
        rc, out, err = self.cli('mapping-run', '--device', target, '--operator-armed', '--rate', str(rate), '--out', path, jacks=jacks, note=note, grant=grant)
        return path, rc, err

    def play(self, record, target=TARGET, rate=48000, **kw):
        return self.cli('play-test', '--device', target, '--operator-armed', '--rate', str(rate), '--seconds', '0.3', '--mapping-record', record, **kw)


class ValidRecord(Rig):
    def test_an_operator_observed_mapping_backs_the_real_run_and_is_never_physical(self):
        rec, rc, err = self.make_record()
        self.assertEqual(rc, 0, err)
        r = json.load(open(rec))
        self.assertEqual(r['device_identity']['key'], '1234:abcd/S1')
        self.assertEqual((r['endpoint']['access'], r['endpoint']['pcm_device']), ('hw', 0))
        self.assertEqual((r['stream']['channels'], r['stream']['rate'], r['stream']['format']), (4, 48000, 'S32_LE'))
        self.assertEqual(r['channel_to_jack'], {'1': 'J1', '2': 'J2', '3': 'J3', '4': 'J4'})
        self.assertTrue(r['hardware_mixer_note'])
        self.assertEqual(r['status'], 'operator-observed-candidate')
        rc, out, err = self.play(rec)
        self.assertEqual(rc, 0, err)
        d = json.loads(out)
        self.assertEqual(d['profile_verification'], 'simulated')             # the experiment profile, NEVER 'physical'
        self.assertIn('never PHYSICAL', d['mapping_evidence'])
        self.assertIn('hardware', d['stream_properties_describe'])

    def test_the_run_reuses_the_profile_of_the_record_not_a_synthetic_default(self):
        rec, *_ = self.make_record()
        d = json.loads(self.play(rec)[1])
        self.assertTrue(d['mapping_evidence'].startswith('operator-observed candidate record'))
        self.assertEqual(d['final']['engine_state'], 'complete')


class RefusedRecords(Rig):
    def assertRefused(self, res, *words):
        rc, out, err = res
        self.assertEqual(rc, 1, err)
        for w in words:
            self.assertIn(w, err)
        self.assertFalse(self.dev.captured)                                  # nothing was written to the device
        self.assertFalse(self.dev.opened)                                    # and it was closed again

    def test_a_missing_record_is_refused(self):
        self.assertRefused(self.cli('play-test', '--device', TARGET, '--operator-armed', '--seconds', '0.3'), 'routing record')

    def test_an_incomplete_mapping_is_refused(self):
        rec, rc, _ = self.make_record(jacks=('J1', 'J2', '', 'J4', ''))      # channel 3 was not heard
        self.assertEqual(rc, 2)
        self.assertRefused(self.play(rec), 'not complete and consistent')

    def test_a_mirrored_mapping_is_refused(self):
        rec, rc, _ = self.make_record(jacks=('J1', 'J1', 'J3', 'J4', ''))
        self.assertEqual(rc, 2)
        self.assertRefused(self.play(rec), 'not complete and consistent')

    def test_a_missing_hardware_mixer_note_is_refused(self):
        rec, rc, _ = self.make_record(note='')
        self.assertEqual(rc, 2)                                              # a run without the mixer note is NOT a candidate
        r = json.load(open(rec))
        self.assertEqual(r['status'], 'not-verified')
        self.assertEqual(r['missing'], ['hardware_mixer_note'])
        self.assertRefused(self.play(rec), 'mixer')

    def test_a_contradictory_table_is_refused(self):
        rec, *_ = self.make_record()
        r = json.load(open(rec)); r['channel_to_jack']['3'] = 'J1'
        json.dump(r, open(rec, 'w'))
        self.assertRefused(self.play(rec), 'contradicts')

    def test_a_different_device_is_refused_even_under_the_same_card_name(self):
        rec, *_ = self.make_record()
        with open(os.path.join(self.tmp.name, 'sys', 'usbdevs', 'usb-0000:00:14.0-1', 'serial'), 'w') as f:
            f.write('S2\n')                                                      # another unit of the same model now answers to the name
        self.assertRefused(self.play(rec), 'different device')

    def test_a_renumbered_card_is_the_same_device(self):
        rec, *_ = self.make_record()
        tmp2 = tempfile.TemporaryDirectory(); self.addCleanup(tmp2.cleanup)
        self.proc, self.sys = F.tree(tmp2.name)
        F.card(tmp2.name, 3, 'Four', '1234:abcd', serial='S1')                    # card index is volatile and not compared
        rc, out, err = self.play(rec)
        self.assertEqual(rc, 0, err)

    def test_a_different_endpoint_is_refused(self):
        rec, *_ = self.make_record()
        r = json.load(open(rec)); r['endpoint']['pcm_device'] = 1
        json.dump(r, open(rec, 'w'))
        self.assertRefused(self.play(rec), 'PCM endpoint')

    def test_a_pcm_endpoint_the_interface_does_not_have_is_refused(self):
        rec, *_ = self.make_record()
        self.assertRefused(self.play(rec, target='hw:CARD=Four,DEV=1'), 'no playback PCM endpoint 1')

    def test_a_different_access_path_is_refused(self):
        rec, *_ = self.make_record()
        self.assertRefused(self.play(rec, target='plughw:CARD=Four,DEV=0', grant=granted(access='plughw', hardware_properties=False)), 'access path')

    def test_a_different_stream_shape_is_refused(self):
        rec, *_ = self.make_record(rate=44100, grant=granted(rate=44100))
        self.assertRefused(self.play(rec), 'rate')

    def test_a_stereo_only_interface_is_not_supported_and_is_never_mirrored(self):
        tmp2 = tempfile.TemporaryDirectory(); self.addCleanup(tmp2.cleanup)
        self.proc, self.sys = F.tree(tmp2.name)
        F.card(tmp2.name, 0, 'Four', '1234:abcd', serial='S1', channels=2)
        self.assertRefused(self.cli('mapping-run', '--device', TARGET, '--operator-armed', '--out', os.path.join(self.scratch, 'x.json')), 'reports only 2-channel')

    def test_a_weak_identity_cannot_back_a_record(self):
        tmp2 = tempfile.TemporaryDirectory(); self.addCleanup(tmp2.cleanup)
        self.proc, self.sys = F.tree(tmp2.name)
        F.card(tmp2.name, 0, 'Four', '1234:abcd', serial=None)                    # a port path only
        rec, *_ = self.make_record()
        r = json.load(open(rec)); self.assertEqual(r['device_identity']['strength'], 'port')
        r['device_identity']['strength'] = 'model-only'
        json.dump(r, open(rec, 'w'))
        self.assertRefused(self.play(rec), 'different device')

    def test_a_record_outside_the_scratch_root_is_refused(self):
        rec, *_ = self.make_record()
        outside = os.path.join(self.tmp.name, 'outside.json')
        os.rename(rec, outside)
        self.assertRefused(self.play(outside), 'scratch root')

    def test_the_null_device_does_not_take_a_record(self):
        rc, _, err = self.cli('play-test', '--device', 'null', '--fake', '--mapping-record', 'x.json')
        self.assertEqual(rc, 1)


class ParameterEvidence(Rig):
    def refused(self, grant, why):
        rc, _, err = self.cli('mapping-run', '--device', TARGET, '--operator-armed', '--out', os.path.join(self.scratch, 'r.json'), grant=grant)
        self.assertEqual(rc, 1, err)
        self.assertIn(why, err)
        self.assertFalse(self.dev.opened)

    def test_an_unknown_parameter_is_not_verified(self):
        self.refused(granted(rate=None), 'could not establish rate')
        self.refused(granted(channels=None, fmt=None), 'could not establish')

    def test_a_failed_query_that_left_everything_unknown_is_refused(self):
        self.refused(O.Granted(None, None, None, None, None), 'could not establish')

    def test_a_granted_value_different_from_the_request_is_refused(self):
        self.refused(granted(channels=2), 'granted 2 ch')

    def test_a_period_or_buffer_beyond_the_experimental_bounds_is_refused(self):
        self.refused(granted(period_frames=O.MAX_PERIOD_FRAMES + 1), 'outside the experimental bounds')
        self.refused(granted(buffer_frames=O.MAX_BUFFER_FRAMES + 1), 'outside the experimental bounds')
        self.refused(granted(period_frames=300, buffer_frames=200), 'outside the experimental bounds')

    def test_a_conversion_capable_path_is_labelled_as_client_properties(self):
        rec, rc, err = self.make_record(name='p.json', target='plughw:CARD=Four,DEV=0', grant=granted(access='plughw', hardware_properties=False))
        self.assertEqual(rc, 0, err)
        self.assertFalse(json.load(open(rec))['stream']['hardware_properties'])
        rc, out, err = self.play(rec, target='plughw:CARD=Four,DEV=0', grant=granted(access='plughw', hardware_properties=False))
        self.assertEqual(rc, 0, err)
        self.assertIn('CLIENT stream only', json.loads(out)['stream_properties_describe'])

    def test_fake_or_simulated_parameters_never_back_a_hardware_record(self):
        rec, *_ = self.make_record()
        r = json.load(open(rec)); r['stream']['source'] = 'simulated'
        json.dump(r, open(rec, 'w'))
        # the record is consistent, but a run whose own granted parameters were not read from a driver is refused
        rc, _, err = self.play(rec, grant=granted(source='simulated'))
        self.assertEqual(rc, 1)
        self.assertIn('not read back from a real driver', err)


class ExploratoryStaysPossible(Rig):
    def test_channel_mapping_runs_before_any_evidence_exists(self):
        rec, rc, err = self.make_record()
        self.assertEqual(rc, 0, err)

    def test_fake_and_null_runs_need_no_mapping_record(self):
        rc, out, err = self.cli('play-test', '--device', 'null', '--fake', '--seconds', '0.3')
        self.assertEqual(rc, 0, err)
        self.assertEqual(json.loads(out)['profile_verification'], 'synthetic experiment profile (simulated)')


if __name__ == '__main__':
    unittest.main()
