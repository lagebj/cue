"""Consumer-side interpretation: decoding, freshness and readiness (pure; fake clock)."""
import copy
import json
import unittest

from cue import presentation as pr
from tests import status_scenarios as sc


def raw(name='normal_operation', **edit):
    snap, lifecycle = sc.scenarios()[name]
    p = sc.payload(snap, lifecycle, **{k: edit.pop(k) for k in ('seq', 'mono') if k in edit})
    if 'instance' in edit:
        p['app']['instance'] = edit['instance']
    return json.dumps(p).encode()


def mutated(fn, name='normal_operation'):
    snap, lifecycle = sc.scenarios()[name]
    p = copy.deepcopy(sc.payload(snap, lifecycle))
    fn(p)
    return json.dumps(p).encode()


class Clock:
    def __init__(self):
        self.t = 100.0

    def __call__(self):
        return self.t


class DecodeTests(unittest.TestCase):
    def test_valid(self):
        self.assertIsNone(pr.decode(raw())[1])

    def test_invalid_payloads(self):
        cases = {'empty': b'', 'garbage': b'\x00\xff{', 'truncated': raw()[:50], 'array': b'[1]', 'other schema': mutated(lambda p: p.update(schema='x')),
                 'no version': mutated(lambda p: p.pop('schema_version')), 'bool version': mutated(lambda p: p.update(schema_version=True)),
                 'missing section': mutated(lambda p: p.pop('audio')), 'bad lifecycle': mutated(lambda p: p['app'].update(lifecycle='x')),
                 'seq string': mutated(lambda p: p.update(seq='1')), 'no state': mutated(lambda p: p['playback'].pop('state')),
                 'oversized': b' ' * (pr.MAX_BYTES + 1)}
        for name, data in cases.items():
            payload, link, why = pr.decode(data)
            self.assertEqual((payload, link), (None, pr.INVALID), name)
            self.assertTrue(why, name)

    def test_unsupported_schema_version_is_incompatible_not_invalid(self):
        self.assertEqual(pr.decode(mutated(lambda p: p.update(schema_version=2)))[1], pr.INCOMPATIBLE)
        self.assertEqual(pr.decode(mutated(lambda p: p.update(schema_version=0)))[1], pr.INCOMPATIBLE)

    def test_unknown_additional_fields_are_ignored(self):
        data = mutated(lambda p: (p.update(future='x'), p['playback'].update(extra=[1])))
        self.assertEqual(pr.StatusLink(same_host=False).update(data, 0.0).link, pr.LIVE)


class FreshnessTests(unittest.TestCase):
    def setUp(self):
        self.clock = Clock()
        self.link = pr.StatusLink(clock=self.clock)

    def feed(self, data):
        return self.link.update(data, self.clock.t)

    def test_no_file_is_waiting_and_never_ready(self):
        v = self.feed(None)
        self.assertEqual((v.link, v.assessment.level, v.assessment.headline), (pr.WAITING, pr.NOT_READY, 'WAITING FOR CUE'))

    def test_fresh_snapshot_is_live(self):
        v = self.feed(raw(seq=1, mono=self.clock.t))
        self.assertEqual((v.link, v.assessment.headline), (pr.LIVE, 'READY'))

    def test_heartbeat_keeps_it_live_and_silence_makes_it_stale_after_two_seconds(self):
        seq = 1
        for _ in range(10):
            self.clock.t += 0.25
            seq += 1
            self.assertEqual(self.feed(raw(seq=seq, mono=self.clock.t)).link, pr.LIVE)
        self.clock.t += 1.9
        self.assertEqual(self.feed(raw(seq=seq, mono=self.clock.t - 1.9)).link, pr.LIVE)   # under the threshold
        self.clock.t += 0.2
        v = self.feed(raw(seq=seq, mono=self.clock.t - 2.1))
        self.assertEqual((v.link, v.assessment.level, v.assessment.headline), (pr.STALE, pr.NOT_READY, 'CONNECTION LOST'))

    def test_stale_state_never_presents_ready_or_playing(self):
        for name in ('state_ready', 'state_playing'):
            link = pr.StatusLink(clock=self.clock)
            link.update(raw(name, seq=1, mono=self.clock.t), self.clock.t)
            v = link.update(raw(name, seq=1, mono=self.clock.t), self.clock.t + 5)
            self.assertEqual(v.link, pr.STALE)
            self.assertNotIn(v.assessment.headline, ('READY', 'PLAYING'))
            self.assertIsNotNone(v.payload, 'the last known state may be shown, but labelled')

    def test_crash_residue_is_stale_on_first_sight_by_the_same_host_clock(self):
        v = self.feed(raw(seq=900, mono=self.clock.t - 30))      # file left behind by a killed process
        self.assertEqual(v.link, pr.STALE)

    def test_a_remote_consumer_has_no_shared_clock_and_uses_receipt_time_only(self):
        link = pr.StatusLink(same_host=False)
        self.assertEqual(link.update(raw(seq=1, mono=-5e6), 0.0).link, pr.LIVE)     # publisher's clock is meaningless here
        self.assertEqual(link.update(raw(seq=2, mono=-5e6), 1.0).link, pr.LIVE)
        self.assertEqual(link.update(raw(seq=2, mono=-5e6), 3.5).link, pr.STALE)    # 2.5 s since the last advance
        self.assertEqual(link.update(raw(seq=3, mono=-5e6), 3.6).link, pr.LIVE)     # recovers by itself

    def test_replayed_or_reordered_messages_do_not_refresh(self):
        self.feed(raw(seq=10, mono=self.clock.t))
        self.clock.t += 3
        self.assertEqual(self.feed(raw(seq=10, mono=self.clock.t)).link, pr.STALE)
        self.assertEqual(self.feed(raw(seq=9, mono=self.clock.t)).link, pr.STALE)

    def test_new_application_instance_is_adopted_even_with_a_lower_sequence(self):
        self.feed(raw(seq=500, mono=self.clock.t, instance='a' * 32))
        self.clock.t += 0.5
        v = self.feed(raw(seq=1, mono=self.clock.t, instance='b' * 32))
        self.assertEqual((v.link, v.note), (pr.LIVE, 'new application instance'))
        self.clock.t += 0.25
        self.assertEqual(self.feed(raw(seq=2, mono=self.clock.t, instance='b' * 32)).note, None)

    def test_invalid_then_valid_recovers_and_invalid_never_keeps_old_state_on_screen(self):
        self.feed(raw(seq=1, mono=self.clock.t))
        v = self.feed(b'{"broken')
        self.assertEqual((v.link, v.payload), (pr.INVALID, None))
        self.assertEqual(v.assessment.level, pr.NOT_READY)
        self.clock.t += 0.25
        self.assertEqual(self.feed(raw(seq=2, mono=self.clock.t)).link, pr.LIVE)

    def test_incompatible_version(self):
        v = self.feed(mutated(lambda p: p.update(schema_version=7)))
        self.assertEqual((v.link, v.assessment.headline, v.assessment.level), (pr.INCOMPATIBLE, 'INCOMPATIBLE STATUS VERSION', pr.NOT_READY))

    def test_graceful_shutdown_is_not_ready_even_while_fresh(self):
        v = self.feed(raw('shutdown', seq=3, mono=self.clock.t))
        self.assertEqual((v.link, v.assessment.level), (pr.SHUTDOWN, pr.NOT_READY))

    def test_initialising_is_not_ready(self):
        v = self.feed(raw('startup', seq=1, mono=self.clock.t))
        self.assertEqual((v.link, v.assessment.headline, v.assessment.level), (pr.LIVE, 'STARTING UP', pr.NOT_READY))

    def test_file_disappearing_after_live_is_not_ready_and_not_waiting_forever_on_old_state(self):
        self.feed(raw(seq=1, mono=self.clock.t))
        self.clock.t += 3
        v = self.feed(None)
        self.assertEqual((v.link, v.assessment.level), (pr.STALE, pr.NOT_READY))

    def test_mono_from_the_future_is_not_trusted(self):
        self.assertEqual(self.feed(raw(seq=1, mono=self.clock.t + 3600)).link, pr.STALE)   # e.g. a different boot

    def test_unreadable_source(self):
        v = self.link.unreadable('permission denied')
        self.assertEqual((v.link, v.payload), (pr.INVALID, None))

    def test_malformed_but_structurally_valid_fields_cannot_crash_the_assessment(self):
        v = self.feed(mutated(lambda p: p['setlist'].update(valid=None) or p['import'].update(last_outcome=5)))
        self.assertEqual(v.assessment.level, pr.NOT_READY)


class ReadinessTests(unittest.TestCase):
    def assess(self, name, edit=None):
        snap, lifecycle = sc.scenarios()[name]
        p = sc.payload(snap, lifecycle)
        if edit:
            edit(p)
        return pr.assess(pr.LIVE, p)

    def texts(self, a, sev=None):
        return [i.text for i in a.issues if sev in (None, i.severity)]

    def test_armed_cue_is_not_readiness(self):
        a = self.assess('audio_missing')
        self.assertEqual(a.level, pr.NOT_READY)
        self.assertEqual(a.headline, 'NOT READY')
        self.assertTrue(any('audio' in t for t in self.texts(a, 'blocking')))

    def test_ambiguous_audio_is_blocking(self):
        self.assertEqual(self.assess('audio_ambiguous').level, pr.NOT_READY)

    def test_missing_controller_is_visible_but_not_blocking(self):
        a = self.assess('controller_missing')
        self.assertEqual(a.level, pr.ATTENTION)
        self.assertTrue(any('controller' in t for t in self.texts(a, 'warning')))

    def test_unconfigured_controller_is_not_a_problem(self):
        self.assertEqual(self.assess('normal_operation', lambda p: p['controller'].update(configured=False, state='none', available=False)).level, pr.READY)

    def test_failed_import_with_retained_cache_is_a_warning_naming_the_retained_setlist(self):
        a = self.assess('failed_import_retained')
        self.assertEqual(a.level, pr.ATTENTION)
        text = ' '.join(self.texts(a, 'warning'))
        self.assertIn('previous setlist is still active', text)
        self.assertIn('cannot be decoded', text)

    def test_success_clears_the_warning(self):
        self.assertEqual(self.assess('failed_import_cleared').level, pr.READY)

    def test_restored_cache_is_informational_only(self):
        a = self.assess('restored_after_restart')
        self.assertEqual(a.level, pr.READY)
        self.assertTrue(any('no import has confirmed' in t for t in self.texts(a, 'info')))

    def test_error_state_is_blocking_with_the_error_text(self):
        a = self.assess('state_error')
        self.assertEqual((a.level, a.headline), (pr.NOT_READY, 'ERROR'))
        self.assertIn('mpv exited', self.texts(a, 'blocking')[0])

    def test_pending_setlist_is_flagged_during_playback(self):
        a = self.assess('pending_setlist')
        self.assertEqual((a.headline, a.level), ('PLAYING', pr.ATTENTION))

    def test_storage_warnings_are_surfaced(self):
        a = self.assess('normal_operation', lambda p: p['storage'].update(warnings=['cleanup failed: x']))
        self.assertEqual(a.level, pr.ATTENTION)

    def test_complete_is_not_presented_as_ready(self):
        a = self.assess('state_complete')
        self.assertEqual((a.headline, a.level), ('SET COMPLETE', pr.ATTENTION))

    def test_deterministic(self):
        self.assertEqual(self.assess('failed_import_retained'), self.assess('failed_import_retained'))


if __name__ == '__main__':
    unittest.main()
