"""R02 (second review): mapping evidence is validated at its SOURCE (mapping-run) and at its CONSUMER (play-test).

Integrated CLI tests on synthetic /proc/asound trees and fault-injected FAKE devices: SIMULATED evidence. No hardware is touched and
nothing here is, or becomes, physical qualification: even a valid record is only an operator-observed candidate.
"""
import json
import os
import unittest
from unittest import mock

from experiments.physical_playback import mapping as M
from experiments.physical_playback import output as O
from experiments.physical_playback import safety, signals
from tests.test_physical_routing_binding import Rig, TARGET, granted

_orig_play_blocks = O.play_blocks


def jl(path):
    with open(path) as f:
        return json.load(f)


def quick_drain(dev, blocks, drain_timeout_s=0.05, expected_frames=None):
    """The same function with a short drain deadline, so a test of a queue that never drains does not wait the production 2 s per step."""
    return _orig_play_blocks(dev, blocks, drain_timeout_s=0.05, expected_frames=expected_frames)


class Producer(Rig):
    """mapping-run must not turn a failed, discarded or incomplete signal into a candidate."""

    def run_mapping(self, dev, **kw):
        path = os.path.join(self.scratch, 'p.json')
        with mock.patch.object(O, 'play_blocks', quick_drain):
            rc, out, err = self.cli('mapping-run', '--device', TARGET, '--operator-armed', '--out', path, dev=dev, **kw)
        return rc, path, err

    def test_every_step_failing_to_drain_is_not_a_candidate_and_stops_after_the_first(self):
        # the reviewer's reproduction: a persistent queue of 256 frames and a drop that always succeeds
        rc, path, err = self.run_mapping(O.FakeOutput(grant=granted(), queue_frames=256))
        r = jl(path)
        self.assertEqual(rc, 1)                                                  # BEFORE: 0
        self.assertEqual(r['status'], 'not-verified')                            # BEFORE: operator-observed-candidate
        self.assertFalse(r['complete_and_consistent'])
        self.assertIn('was not played to its end', r['problem'])
        s0 = r['steps_played']['0']
        self.assertEqual((s0['drained'], s0['stopped'], s0['completed']), (False, True, False))
        self.assertEqual(list(r['steps_played']), ['0'])                         # no further step was played
        self.assertEqual(self.dev.counters.frames_written, signals.step_total_frames(1, 48000))   # only the first step's signal was ever written

    def test_a_failed_drain_with_a_successful_drop_is_not_a_completed_observation(self):
        rc, path, err = self.run_mapping(O.FakeOutput(grant=granted(), drain_start_fails=True))
        r = jl(path)
        self.assertEqual(rc, 1)
        self.assertTrue(r['steps_played']['0']['stopped'])
        self.assertFalse(r['steps_played']['0']['completed'])
        self.assertEqual(r['status'], 'not-verified')

    def test_an_underrun_in_a_step_is_recorded_and_stops_the_run(self):
        rc, path, err = self.run_mapping(O.FakeOutput(grant=granted(), underrun_at_write=1))
        r = jl(path)
        self.assertEqual(rc, 1)
        self.assertTrue(r['steps_played']['0']['underrun'])
        self.assertEqual(r['status'], 'not-verified')

    def test_a_missing_mixer_note_never_produces_a_candidate(self):
        rc, path, err = self.run_mapping(O.FakeOutput(grant=granted()), note='')
        r = jl(path)
        self.assertEqual(rc, 2)
        self.assertEqual((r['status'], r['missing']), ('not-verified', ['hardware_mixer_note']))

    def test_an_interruption_is_recorded_on_its_step_and_is_not_a_candidate(self):
        dev = O.FakeOutput(grant=granted())
        real = dev.write
        count = {'n': 0}
        def interrupting(data):
            count['n'] += 1
            if count['n'] == 5:
                raise KeyboardInterrupt
            return real(data)
        dev.write = interrupting
        rc, path, err = self.run_mapping(dev)
        r = jl(path)
        self.assertEqual(rc, 130)
        self.assertTrue(r['interrupted'])
        self.assertEqual(r['status'], 'not-verified')
        self.assertTrue(r['steps_played']['0']['interrupted'])
        self.assertFalse(r['steps_played']['0']['completed'])

    def test_a_skipped_step_leaves_the_record_incomplete(self):
        answers = iter(['SOUND', 'SOUND', 'nope', 'SOUND', 'SOUND'])           # step 2 declined
        with mock.patch.object(safety, 'confirm_each', lambda p, input_fn=None: next(answers) == 'SOUND'):
            rc, path, err = self.run_mapping(O.FakeOutput(grant=granted()))
        r = jl(path)
        self.assertEqual(rc, 2)
        self.assertTrue(r['steps_played']['2']['skipped'])
        self.assertEqual(r['status'], 'not-verified')

    def test_a_valid_complete_mapping_is_a_candidate_with_per_step_evidence(self):
        rc, path, err = self.run_mapping(O.FakeOutput(grant=granted()))
        r = jl(path)
        self.assertEqual(rc, 0, err)
        self.assertEqual(r['status'], 'operator-observed-candidate')
        self.assertEqual(sorted(r['steps_played'], key=int), ['0', '1', '2', '3', '4'])
        for i, s in r['steps_played'].items():
            self.assertTrue(s['completed'] and s['drained'] and s['stopped'] and not s['underrun'], i)
            self.assertEqual(s['frames'], s['expected_frames'])
        self.assertTrue(r['evidence_basis']['machine_verifiable'] and r['evidence_basis']['operator_attested'])


class Consumer(Rig):
    """play-test must RECONSTRUCT the evidence; a hand-edited or damaged record that still says 'candidate' is refused."""

    def setUp(self):
        super().setUp()
        self.rec, rc, err = self.make_record()
        assert rc == 0, err
        self.good = jl(self.rec)

    def edited(self, mutate, name='edited.json'):
        r = json.loads(json.dumps(self.good))
        mutate(r)
        path = os.path.join(self.scratch, name)
        with open(path, 'w') as f:
            json.dump(r, f)
        return path

    def assertRefused(self, path, *words):
        rc, out, err = self.play(path)
        self.assertEqual(rc, 1, err)
        for w in words:
            self.assertIn(w, err)
        self.assertFalse(self.dev.captured)
        self.assertFalse(self.dev.opened)

    def test_the_unedited_record_backs_the_run(self):
        rc, out, err = self.play(self.rec)
        self.assertEqual(rc, 0, err)
        d = json.loads(out)
        self.assertEqual(d['profile_verification'], 'simulated')
        self.assertTrue(d['operator_attestation']['mixer_settings_attested_unchanged'])
        self.assertTrue(d['operator_attestation']['machine_verified'] and d['operator_attestation']['operator_attested'])

    def test_a_missing_silence_observation(self):
        def m(r):
            r['results'].pop()
            r['steps_played'].pop('4')
        self.assertRefused(self.edited(m), 'step identities')

    def test_a_duplicate_channel_observation(self):
        def m(r):
            r['results'][2] = dict(r['results'][1])
        self.assertRefused(self.edited(m), 'step identities')

    def test_two_channels_on_the_same_physical_jack_even_when_the_flags_say_candidate(self):
        def m(r):
            r['results'][1]['heard'] = ['J1']
            r['channel_to_jack']['2'] = 'J1'
            r['shared_jacks'] = {}
        self.assertRefused(self.edited(m), 'one jack answers more than one channel')

    def test_one_channel_heard_on_two_jacks(self):
        def m(r):
            r['results'][0]['heard'] = ['J1', 'J9']
        self.assertRefused(self.edited(m), 'exactly one is required')

    def test_sound_during_the_silence_step(self):
        def m(r):
            r['results'][4]['heard'] = ['PHONES']
        self.assertRefused(self.edited(m), 'silence')

    def test_a_missing_playback_step(self):
        def m(r):
            r['steps_played'].pop('2')
        self.assertRefused(self.edited(m), 'playback result of at least one step is missing')

    def test_a_step_whose_signal_was_not_drained_even_if_it_was_stopped(self):
        def m(r):
            r['steps_played']['1'].update({'drained': False, 'completed': False})
        self.assertRefused(self.edited(m), 'was not played to its end')

    def test_a_step_that_submitted_fewer_frames_than_a_complete_signal(self):
        def m(r):
            r['steps_played']['3']['frames'] = r['steps_played']['3']['expected_frames'] = 100
        self.assertRefused(self.edited(m), 'a complete step is')

    def test_a_skipped_step(self):
        def m(r):
            r['steps_played']['0'] = {'skipped': True, 'completed': False}
        self.assertRefused(self.edited(m), 'skipped')

    def test_contradictory_interruption_and_problem_flags(self):
        for mutate, word in ((lambda r: r.update(interrupted=True), 'interrupted'), (lambda r: r.update(problem='step 2 failed'), 'recorded a problem')):
            path = self.edited(mutate, name=f'c{word[:3]}.json')
            self.assertRefused(path, 'contradictory')
            self.assertRefused(path, word)

    def test_missing_interruption_flags_are_not_assumed_clean(self):
        def m(r):
            del r['interrupted']
            del r['problem']
        self.assertRefused(self.edited(m), 'interrupted')

    def test_simulated_source_provenance_presented_as_queried_hardware(self):
        def m(r):
            r['stream']['source'] = 'simulated'
        self.assertRefused(self.edited(m), 'not read back from a driver')

    def test_a_record_claiming_hardware_figures_through_a_converting_path(self):
        def m(r):
            r['stream']['hardware_properties'] = True
            r['endpoint']['access'] = 'plughw'
        self.assertRefused(self.edited(m), 'access path')

    def test_this_runs_stream_not_being_queried_is_refused(self):
        rc, out, err = self.play(self.rec, grant=granted(source='simulated'))
        self.assertEqual(rc, 1)
        self.assertIn('simulated', err)

    def test_missing_mixer_settings(self):
        def m(r):
            r['hardware_mixer_note'] = '   '
        self.assertRefused(self.edited(m), 'mixer')

    def test_a_bus_map_that_mirrors_a_channel(self):
        def m(r):
            r['bus_map'] = [['A', [1, 2]], ['B', [2, 3]]]
        self.assertRefused(self.edited(m), 'bus map')

    def test_malformed_records_are_refusals_not_crashes(self):
        for name, mutate in (('res-str', lambda r: r.update(results='ok')), ('res-none', lambda r: r.update(results=None)),
                             ('played-list', lambda r: r.update(steps_played=[])), ('heard-int', lambda r: r['results'][0].update(heard=5)),
                             ('step-str', lambda r: r['results'][0].update(step='0')), ('stream-null', lambda r: r.update(stream=None)),
                             ('ep-str', lambda r: r.update(endpoint='x')), ('ident-str', lambda r: r.update(device_identity='x')),
                             ('schema', lambda r: r.update(schema='cue-v6-routing-record/2')), ('bool-step', lambda r: r['results'][0].update(step=False))):
            path = self.edited(mutate, name=f'{name}.json')
            rc, out, err = self.play(path)
            self.assertEqual(rc, 1, name)
            self.assertIn('refused', err, name)
            self.assertNotIn('Traceback', err, name)

    def test_a_non_object_record_is_refused(self):
        path = os.path.join(self.scratch, 'list.json')
        with open(path, 'w') as f:
            json.dump([1, 2], f)
        rc, out, err = self.play(path)
        self.assertEqual(rc, 1)
        self.assertIn('not a JSON object', err)

    def test_the_operator_must_attest_the_mixer_settings_are_unchanged(self):
        rc, out, err = self.play(self.rec, attest='yes')
        self.assertEqual(rc, 1)
        self.assertIn('did not attest', err)
        self.assertIn(self.good['hardware_mixer_note'], err)                       # the recorded settings are shown to the operator
        self.assertFalse(self.dev.captured)
        self.assertFalse(self.dev.opened)

    def test_every_reason_is_listed_not_just_the_first(self):
        def m(r):
            r['hardware_mixer_note'] = ''
            r['steps_played'].pop('1')
            r['problem'] = 'x'
        rc, out, err = self.play(self.edited(m))
        self.assertEqual(rc, 1)
        for w in ('mixer', 'playback result', 'recorded a problem'):
            self.assertIn(w, err)


class AfterRenumbering(Rig):
    def test_a_valid_mapping_after_alsa_card_renumbering_is_the_same_device(self):
        rec, rc, err = self.make_record()
        self.assertEqual(rc, 0, err)
        import tempfile
        from tests import physrig as F
        tmp2 = tempfile.TemporaryDirectory(); self.addCleanup(tmp2.cleanup)
        self.proc, self.sys = F.tree(tmp2.name)
        F.card(tmp2.name, 3, 'Four', '1234:abcd', serial='S1', channels=4)
        rc, out, err = self.play(rec)
        self.assertEqual(rc, 0, err)


class RecordStaysACandidate(unittest.TestCase):
    def test_nothing_in_the_record_vocabulary_is_physical(self):
        self.assertEqual(M.STATUS_CANDIDATE, 'operator-observed-candidate')
        text = ' '.join(M.MACHINE_VERIFIABLE + M.OPERATOR_ATTESTED).lower()
        self.assertNotIn('qualified', text)


if __name__ == '__main__':
    unittest.main()
