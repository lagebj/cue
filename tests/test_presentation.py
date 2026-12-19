"""Consumer-side interpretation: decoding, freshness and readiness (pure; fake clock)."""
import copy
import json
import unittest

from cue import presentation as pr
from cue.status import ImportStatus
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
        self.assertEqual(link.update(raw(seq=1, mono=5e6), 0.0).link, pr.LIVE)     # publisher's clock is meaningless here
        self.assertEqual(link.update(raw(seq=2, mono=5e6), 1.0).link, pr.LIVE)
        self.assertEqual(link.update(raw(seq=2, mono=5e6), 3.5).link, pr.STALE)    # 2.5 s since the last advance
        self.assertEqual(link.update(raw(seq=3, mono=5e6), 3.6).link, pr.LIVE)     # recovers by itself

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

    def test_indeterminate_audio_is_reported_as_uncertain_not_as_disconnected(self):
        a = self.assess('audio_indeterminate')
        self.assertEqual((a.level, a.headline), (pr.NOT_READY, 'NOT READY'))
        self.assertEqual(self.texts(a, 'blocking'), ['cannot inspect USB audio interfaces; GO is refused until they can be read'])
        self.assertNotIn('no USB audio interface connected', ' '.join(self.texts(a)))

    def test_indeterminate_audio_while_playing_does_not_imply_playback_stopped(self):
        a = self.assess('audio_indeterminate_playing')
        self.assertEqual((a.headline, a.level), ('PLAYING', pr.ATTENTION))
        self.assertEqual(self.texts(a, 'blocking'), [])
        self.assertTrue(any('cannot inspect' in t for t in self.texts(a, 'warning')))

    def test_a_v1_message_without_the_optional_field_is_still_valid_and_conservative(self):
        for name, level in (('audio_missing', pr.NOT_READY), ('audio_indeterminate', pr.NOT_READY), ('normal_operation', pr.READY)):
            payload = json.loads(mutated(lambda p: p['audio'].pop('indeterminate'), name))
            self.assertIsNone(pr.decode(json.dumps(payload).encode())[1], name)
            self.assertEqual(pr.assess(pr.LIVE, payload).level, level, name)

    def test_the_optional_field_is_validated_when_present(self):
        for bad in ('yes', 1, None, []):
            data, link, why = pr.decode(mutated(lambda p, b=bad: p['audio'].update(indeterminate=b)))
            self.assertEqual((data, link), (None, pr.INVALID), repr(bad))
            self.assertIn('audio.indeterminate', why)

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
        self.assertIn('the player exited before it was ready', self.texts(a, 'blocking')[0])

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


def edited(name, fn):
    snap, lifecycle = sc.scenarios()[name]
    p = copy.deepcopy(sc.payload(snap, lifecycle))
    fn(p)
    return json.dumps(p).encode()


class StrictValidationTests(unittest.TestCase):
    """The decoding boundary: nothing the assessment or the renderer consumes is trusted unchecked."""

    def rejected(self, fn, name='state_playing'):
        payload, link, why = pr.decode(edited(name, fn))
        self.assertEqual((payload, link), (None, pr.INVALID), why)
        self.assertTrue(why)
        v = pr.StatusLink(same_host=False).update(edited(name, fn), 0.0)
        self.assertEqual((v.link, v.assessment.level), (pr.INVALID, pr.NOT_READY))
        self.assertNotIn(v.assessment.headline, ('READY', 'PLAYING'))

    def test_reproduced_progress_string_is_invalid_not_a_render_crash(self):
        self.rejected(lambda p: p['playback'].update(progress='x'))

    def test_reproduced_bad_timestamp_and_missing_health_fields_are_invalid_not_ready(self):
        def edit(p):
            p['mono'] = 'now'
            for k in ('audio', 'controller', 'storage'):
                p.pop(k)
            p['setlist'].pop('valid')
        self.rejected(edit, 'state_ready')

    def test_non_finite_numbers_are_rejected_at_parse_time(self):
        for token in ('NaN', 'Infinity', '-Infinity'):
            raw = json.dumps(sc.payload(*sc.scenarios()['state_ready'])).replace('"mono": 1000.0', f'"mono": {token}').encode()
            self.assertIn(token.encode(), raw)
            self.assertEqual(pr.decode(raw)[1], pr.INVALID, token)
        self.rejected(lambda p: p['playback'].update(progress=float('nan')))
        self.rejected(lambda p: p.update(mono=float('inf')))

    def test_bad_types_and_ranges(self):
        cases = {
            'mono negative': lambda p: p.update(mono=-1), 'mono huge': lambda p: p.update(mono=1e300),
            'mono bool': lambda p: p.update(mono=True), 'seq negative': lambda p: p.update(seq=-1), 'seq huge': lambda p: p.update(seq=10 ** 30),
            'seq float': lambda p: p.update(seq=1.5), 'instance empty': lambda p: p['app'].update(instance=''),
            'instance long': lambda p: p['app'].update(instance='x' * 500), 'instance int': lambda p: p['app'].update(instance=5),
            'engine state': lambda p: p['playback'].update(state='paused'), 'engine state int': lambda p: p['playback'].update(state=3),
            'progress >1': lambda p: p['playback'].update(progress=1.5), 'progress <0': lambda p: p['playback'].update(progress=-0.1),
            'position 0': lambda p: p['playback'].update(position=0), 'position > total': lambda p: p['playback'].update(position=99),
            'total negative': lambda p: p['playback'].update(total=-1), 'total huge': lambda p: p['playback'].update(total=10 ** 12),
            'duration negative': lambda p: p['playback'].update(duration=-3), 'duration huge': lambda p: p['playback'].update(duration=1e12),
            'elapsed str': lambda p: p['playback'].update(elapsed='1'), 'remaining list': lambda p: p['playback'].update(remaining=[1]),
            'go not object': lambda p: p['playback'].update(go=True), 'go.available str': lambda p: p['playback']['go'].update(available='yes'),
            'go.reason int': lambda p: p['playback']['go'].update(reason=4), 'armed str': lambda p: p['playback'].update(armed='no'),
            'filename int': lambda p: p['playback'].update(filename=7), 'filename huge': lambda p: p['playback'].update(filename='x' * 100000),
            'session negative': lambda p: p['playback'].update(session=-4),
            'setlist.valid null': lambda p: p['setlist'].update(valid=None), 'setlist.cues str': lambda p: p['setlist'].update(cues='3'),
            'setlist.origin': lambda p: p['setlist'].update(origin='usb'), 'setlist.warnings str': lambda p: p['setlist'].update(warnings='x'),
            'setlist.warnings items': lambda p: p['setlist'].update(warnings=[1, 2]), 'warnings too many': lambda p: p['setlist'].update(warnings=['w'] * 1000),
            'warnings nested': lambda p: p['setlist'].update(warnings=[['x']]),
            'import.state': lambda p: p['import'].update(state='bogus'), 'import.progress': lambda p: p['import'].update(progress=7),
            'import.pending str': lambda p: p['import'].update(pending='x'), 'import.errors dict': lambda p: p['import'].update(errors={}),
            'outcome str': lambda p: p['import'].update(last_outcome='failed'),
            'outcome result': lambda p: p['import'].update(last_outcome={'result': 'weird', 'ok': False, 'detail': None, 'previous_setlist_retained': True}),
            'outcome missing key': lambda p: p['import'].update(last_outcome={'result': 'failed', 'ok': False}),
            'audio.state': lambda p: p['audio'].update(state='great'), 'audio.missing str': lambda p: p['audio'].update(missing='no'),
            'audio.interfaces': lambda p: p['audio'].update(interfaces='iD4'),
            'controller.state': lambda p: p['controller'].update(state='happy'), 'controller.available': lambda p: p['controller'].update(available=1),
            'controller.last_accepted': lambda p: p['controller'].update(last_accepted='yes'),
            'storage.usage negative': lambda p: p['storage'].update(cache_usage_bytes=-1), 'storage.free float': lambda p: p['storage'].update(free_bytes=1.5),
            'storage.warnings': lambda p: p['storage'].update(warnings=[None]), 'storage.known': lambda p: p['storage'].update(known='yes'),
            'lifecycle': lambda p: p['app'].update(lifecycle='paused'), 'heartbeat': lambda p: p.update(heartbeat_interval=0),
            'section is list': lambda p: p.update(playback=[]),
        }
        for name, fn in cases.items():
            payload, link, why = pr.decode(edited('state_playing', fn))
            self.assertEqual((payload, link), (None, pr.INVALID), f'{name} was accepted')

    def test_missing_required_fields_in_every_section(self):
        snap, lifecycle = sc.scenarios()['failed_import_retained']
        base = sc.payload(snap, lifecycle)
        paths = [(s, k) for s, v in base.items() if isinstance(v, dict) for k in v] + [(None, k) for k in ('seq', 'mono', 'schema_version', 'heartbeat_interval')]
        paths += [('import', 'last_outcome', k) for k in base['import']['last_outcome']] + [('playback', 'go', 'available')]
        paths.remove(('audio', 'indeterminate'))     # additive after v1: its absence is tested separately
        for path in paths:
            p = copy.deepcopy(base)
            d = p
            for part in path[:-1]:
                if part:
                    d = d[part]
            d.pop(path[-1])
            self.assertIsNotNone(pr.decode(json.dumps(p).encode())[2], f'missing {path} was accepted')

    def test_unknown_additive_fields_are_ignored_at_every_level(self):
        def add(p):
            p['future'] = {'x': 1}
            for k in ('app', 'playback', 'setlist', 'import', 'audio', 'controller', 'storage'):
                p[k]['added_later'] = [1, 2]
            p['playback']['go']['more'] = 'x'
        self.assertEqual(pr.StatusLink(same_host=False).update(edited('failed_import_retained', add), 0.0).link, pr.LIVE)

    def test_every_golden_fixture_is_valid(self):
        for name in sc.scenarios():
            with open(sc.fixture_path(name), 'rb') as f:
                self.assertIsNone(pr.decode(f.read())[1], name)

    def test_hostile_json_shapes_cannot_crash_or_exhaust(self):
        for raw in (b'[' * 30000, b'{"a":' * 5000, b'{"schema":"cue.status","schema_version":1,"app":' + b'{"a":' * 3000,
                    b'9' * 20000, b'"' + b'x' * 30000 + b'"', b'{"schema":"cue.status","schema_version":' + b'9' * 5000 + b'}'):
            payload, link, why = pr.decode(raw)
            self.assertEqual((payload, link), (None, pr.INVALID))

    def test_dashboard_never_crashes_on_a_decoded_but_odd_message(self):
        from cue import status_view as sv
        odd = edited('state_playing', lambda p: p['playback'].update(position=1, total=1, progress=1.0, elapsed=0, remaining=0, duration=0))
        v = pr.StatusLink(same_host=False).update(odd, 0.0)
        self.assertTrue(sv.render(v))


class FreshnessHistoryTests(unittest.TestCase):
    """Invalid messages invalidate the picture but never erase the sequence/freshness history."""

    def setUp(self):
        self.msg = lambda seq, inst='a' * 32, mono=0.0: raw('state_ready', seq=seq, mono=mono, instance=inst)

    def run_model(self, same_host):
        clock = Clock()
        link = pr.StatusLink(same_host=same_host, clock=clock)
        feed = lambda data: link.update(data, clock.t)
        mono = lambda: clock.t
        return clock, link, feed, mono

    def test_replay_of_a_stale_snapshot_after_garbage_does_not_revive_it(self):
        for same_host in (True, False):
            clock, link, feed, mono = self.run_model(same_host)
            self.assertEqual(feed(self.msg(5, mono=mono())).link, pr.LIVE)
            clock.t += 5
            self.assertEqual(feed(self.msg(5, mono=clock.t - 5)).link, pr.STALE)
            v = feed(b'{garbage')
            self.assertEqual((v.link, v.payload), (pr.INVALID, None))
            v = feed(self.msg(5, mono=clock.t - 5))
            self.assertEqual((v.link, v.payload), (pr.INVALID, None), f'replay revived the state (same_host={same_host})')
            self.assertNotEqual(v.assessment.headline, 'READY')

    def test_repeated_invalid_payloads_keep_the_history(self):
        clock, link, feed, mono = self.run_model(False)
        feed(self.msg(7, mono=mono()))
        clock.t += 3
        for junk in (b'', b'{', b'[]', b'\xff', b'x' * 70000, b'{"schema":"cue.status","schema_version":9}'):
            self.assertIn(feed(junk).link, (pr.INVALID, pr.INCOMPATIBLE))
        for seq in (7, 6):    # the remembered verdict is the last bad read's (here: incompatible), never live
            v = feed(self.msg(seq, mono=0))
            self.assertIn(v.link, (pr.INVALID, pr.INCOMPATIBLE))
            self.assertIsNone(v.payload)
        self.assertEqual(feed(self.msg(8, mono=0)).link, pr.LIVE)

    def test_a_genuinely_newer_message_after_garbage_restores_live(self):
        for same_host in (True, False):
            clock, link, feed, mono = self.run_model(same_host)
            feed(self.msg(5, mono=mono()))
            clock.t += 5
            feed(b'junk')
            self.assertEqual(feed(self.msg(6, mono=clock.t)).link, pr.LIVE)

    def test_new_instance_after_garbage_is_adopted_with_a_lower_sequence(self):
        clock, link, feed, mono = self.run_model(True)
        feed(self.msg(500, mono=mono()))
        clock.t += 5
        feed(b'junk')
        v = feed(self.msg(1, inst='b' * 32, mono=clock.t))
        self.assertEqual((v.link, v.note), (pr.LIVE, 'new application instance'))

    def test_missing_file_after_garbage_is_stale_not_waiting_and_recovery_works(self):
        clock, link, feed, mono = self.run_model(False)
        feed(self.msg(3, mono=0))
        feed(b'junk')
        self.assertEqual(feed(None).link, pr.STALE)
        clock.t += 1
        self.assertEqual(feed(self.msg(4, mono=0)).link, pr.LIVE)

    def test_duplicates_and_reordering_do_not_refresh(self):
        clock, link, feed, mono = self.run_model(False)
        feed(self.msg(10, mono=0))
        clock.t += 2.5
        self.assertEqual(feed(self.msg(10, mono=0)).link, pr.STALE)
        self.assertEqual(feed(self.msg(9, mono=0)).link, pr.STALE)
        self.assertEqual(feed(self.msg(11, mono=0)).link, pr.LIVE)

    def test_a_remote_consumer_with_an_unrelated_clock_follows_receipt_time_only(self):
        link = pr.StatusLink(same_host=False)
        self.assertEqual(link.update(self.msg(1, mono=9e8), 0.0).link, pr.LIVE)
        link.update(b'junk', 1.0)
        self.assertEqual(link.update(self.msg(2, mono=-1.0 + 1e9), 1.5).link, pr.LIVE)
        self.assertEqual(link.update(self.msg(2, mono=9e8), 4.0).link, pr.STALE)
        link.update(b'junk', 4.1)
        self.assertEqual(link.update(self.msg(2, mono=9e8), 4.2).link, pr.INVALID)
        self.assertEqual(link.update(self.msg(3, mono=9e8), 4.3).link, pr.LIVE)


class SetlistStatusTests(unittest.TestCase):
    """The operator can tell five situations apart; none is presented as a successful activation."""

    def lines(self, name, edit=None):
        snap, lifecycle = sc.scenarios()[name]
        p = sc.payload(snap, lifecycle)
        if edit:
            edit(p)
        return pr.setlist_status(p)

    def test_confirmed_active_setlist(self):
        def confirmed(p):
            p['setlist']['confirmed_this_session'] = True
        self.assertEqual(self.lines('normal_operation', confirmed), ['active setlist confirmed by an import in this run'])

    def test_cached_setlist_restored_after_restart_is_not_confirmed(self):
        out = self.lines('restored_after_restart')
        self.assertEqual(len(out), 1)
        self.assertIn('restored from the cache at start; no import has confirmed it', out[0])

    def test_import_in_progress_leaves_the_older_setlist_in_use_and_is_not_an_activation(self):
        out = self.lines('import_in_progress')
        self.assertIn('restored from the cache', out[0])
        self.assertIn('import in progress (copying); the current setlist is not active until activation', out)
        self.assertFalse(any('confirmed by an import' in l for l in out))

    def test_validated_setlist_awaiting_activation(self):
        self.assertIn('a validated setlist is PENDING; it is not active yet', self.lines('pending_setlist'))

    def test_rejected_replacement_while_the_old_setlist_stays_active(self):
        out = self.lines('failed_import_retained')
        self.assertIn('last import FAILED: the previous setlist is STILL ACTIVE', out)

    def test_failed_replacement_after_a_confirmed_import_keeps_the_earlier_confirmation(self):
        app = sc.make_app()
        app.set_import_status(ImportStatus('activated', '3 cues'))
        app.set_import_status(ImportStatus('failed', 'bad'))
        out = pr.setlist_status(sc.payload(app.snapshot(), 'operational'))
        self.assertEqual(out[0], 'active setlist confirmed by an import in this run')
        self.assertIn('last import FAILED: the previous setlist is STILL ACTIVE', out)

    def test_failure_with_no_setlist_says_none_is_active(self):
        app = sc.make_app(names=())
        app.set_import_status(ImportStatus('failed', 'bad'))
        out = pr.setlist_status(sc.payload(app.snapshot(), 'operational'))
        self.assertEqual(out, ['no active setlist', 'last import FAILED: no setlist is active'])

    def test_connected_controller_is_not_ready_in_the_assessment(self):
        from cue.status import ControllerStatus
        app = sc.make_app()
        app.set_controller_status(ControllerStatus('connected', None, 'x', 'Pedal'))
        a = pr.assess(pr.LIVE, sc.payload(app.snapshot(), 'operational'))
        self.assertEqual(a.level, pr.ATTENTION)
        self.assertTrue(any('not yet ready' in i.text for i in a.issues))


class NumericBoundsTests(unittest.TestCase):
    """P1 (PR #8 final review): huge integers must be rejected by bounds, never raise OverflowError."""

    HUGE = 10 ** 400

    FIELDS = (('normal_operation', lambda p, v: p.update(mono=v)),
              ('normal_operation', lambda p, v: p.update(heartbeat_interval=v)),
              ('state_playing', lambda p, v: p['playback'].update(duration=v)),
              ('state_playing', lambda p, v: p['playback'].update(elapsed=v)),
              ('state_playing', lambda p, v: p['playback'].update(remaining=v)),
              ('state_playing', lambda p, v: p['playback'].update(progress=v)),
              ('import_in_progress', lambda p, v: p['import'].update(progress=v)))

    def decode_with(self, name, edit, value):
        return pr.decode(edited(name, lambda p: edit(p, value)))

    def test_decode_never_raises_for_oversized_integers_and_returns_invalid(self):
        for name, edit in self.FIELDS:
            for value in (self.HUGE, -self.HUGE, 10 ** 4000):
                payload, link, why = self.decode_with(name, edit, value)
                self.assertEqual((payload, link), (None, pr.INVALID), (name, value))

    def test_booleans_are_never_numbers(self):
        for name, edit in self.FIELDS:
            for value in (True, False):
                self.assertEqual(self.decode_with(name, edit, value)[1], pr.INVALID, (name, value))

    def test_non_finite_floats_and_out_of_range_floats(self):
        for name, edit in self.FIELDS:
            for value in (float('nan'), float('inf'), float('-inf'), 1e308, -1e308, -0.5):
                self.assertEqual(self.decode_with(name, edit, value)[1], pr.INVALID, (name, value))

    def test_valid_boundary_values_are_accepted(self):
        ok = (('normal_operation', lambda p, v: p.update(mono=v), (0, 0.0, 1e10, 10 ** 10)),
              ('normal_operation', lambda p, v: p.update(heartbeat_interval=v), (0.01, 60, 0.25)),
              ('state_playing', lambda p, v: p['playback'].update(duration=v), (0, 1e7, 10 ** 7)),
              ('state_playing', lambda p, v: p['playback'].update(progress=v), (0, 1, 0.0, 1.0)),
              ('import_in_progress', lambda p, v: p['import'].update(progress=v), (0, 1, 0.5)))
        for name, edit, values in ok:
            for v in values:
                payload, link, why = self.decode_with(name, edit, v)
                self.assertIsNone(link, (name, v, why))

    def test_an_unexpected_exception_in_validation_cannot_escape_the_decoding_boundary(self):
        from unittest import mock
        with mock.patch.object(pr, '_check', side_effect=OverflowError('boom')):
            payload, link, why = pr.decode(raw())
        self.assertEqual((payload, link), (None, pr.INVALID))
        self.assertIn('validation', why)

    def test_the_consumer_survives_and_recovers_after_an_oversized_value(self):
        link = pr.StatusLink(same_host=False)
        self.assertEqual(link.update(raw(seq=1, mono=1.0), 0.0).link, pr.LIVE)
        v = link.update(edited('normal_operation', lambda p: p.update(mono=self.HUGE, seq=2)), 0.1)
        self.assertEqual((v.link, v.payload, v.assessment.level), (pr.INVALID, None, pr.NOT_READY))
        self.assertEqual(link.update(raw(seq=3, mono=1.0), 0.2).link, pr.LIVE)

    def test_the_dashboard_exits_3_without_a_traceback(self):
        import subprocess, sys, tempfile
        root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, 's.json')
            with open(path, 'wb') as f:
                f.write(edited('normal_operation', lambda p: p.update(mono=self.HUGE)))
            r = subprocess.run([sys.executable, '-m', 'cue.status_view', '--once', '--file', path], cwd=root,
                               env=dict(os.environ, PYTHONPATH=root), capture_output=True, text=True)
        self.assertEqual(r.returncode, 3)
        self.assertIn('INVALID STATUS', r.stdout)
        self.assertNotIn('Traceback', r.stderr)

    def test_all_golden_fixtures_still_decode(self):
        for name in sc.scenarios():
            with open(sc.fixture_path(name), 'rb') as f:
                self.assertIsNone(pr.decode(f.read())[1], name)


import os  # noqa: E402  (used by the dashboard test above)


class AcceptedStateOrderingTests(unittest.TestCase):
    """P2 (PR #8 final review): the accepted payload only ever moves forward; invalidation needs a newer message."""

    def msg(self, name, seq, inst='a' * 32, mono=0.0):
        return raw(name, seq=seq, mono=mono, instance=inst)

    def headline(self, v):
        return v.assessment.headline

    def model(self, same_host):
        clock = Clock()
        link = pr.StatusLink(same_host=same_host, clock=clock)
        return clock, link

    def test_reordered_older_message_never_replaces_the_newest_accepted_state(self):
        for same_host in (True, False):
            clock, link = self.model(same_host)
            clock.t = 100.0
            m = lambda name, seq: self.msg(name, seq, mono=clock.t)
            seen = []
            for name, seq in (('state_ready', 42), ('state_playing', 43), ('state_ready', 42)):
                v = link.update(m(name, seq), clock.t)
                clock.t += 0.25
                seen.append((self.headline(v), v.payload['seq'], v.payload['playback']['state'], v.link))
            self.assertEqual([s[0] for s in seen], ['READY', 'PLAYING', 'PLAYING'], same_host)
            self.assertEqual([s[1] for s in seen], [42, 43, 43])
            self.assertEqual({s[3] for s in seen}, {pr.LIVE})

    def test_a_conflicting_duplicate_sequence_does_not_change_the_accepted_payload(self):
        clock, link = self.model(False)
        link.update(self.msg('state_playing', 43), 0.0)
        v = link.update(self.msg('state_ready', 43), 0.1)
        self.assertEqual((v.payload['playback']['state'], self.headline(v)), ('playing', 'PLAYING'))

    def test_equal_and_lower_sequences_do_not_refresh_freshness(self):
        clock, link = self.model(False)
        link.update(self.msg('state_ready', 10), 0.0)
        self.assertEqual(link.update(self.msg('state_playing', 10), 1.9).link, pr.LIVE)
        v = link.update(self.msg('state_playing', 9), 2.1)
        self.assertEqual((v.link, v.payload['seq'], v.payload['playback']['state']), (pr.STALE, 10, 'ready'))
        self.assertEqual(link.update(self.msg('state_playing', 10), 10.0).link, pr.STALE)

    def test_invalid_then_duplicate_within_the_freshness_window_stays_invalid(self):
        for same_host in (True, False):
            clock, link = self.model(same_host)
            clock.t = 50.0
            first = link.update(self.msg('state_ready', 42, mono=clock.t), clock.t)
            self.assertEqual((self.headline(first), first.link), ('READY', pr.LIVE))
            clock.t += 0.25
            bad = link.update(b'{malformed', clock.t)
            clock.t += 0.25
            dup = link.update(self.msg('state_ready', 42, mono=50.0), clock.t)
            clock.t += 0.25
            dup2 = link.update(self.msg('state_ready', 42, mono=50.0), clock.t)
            for v in (bad, dup, dup2):
                self.assertEqual((v.link, v.payload, v.assessment.headline), (pr.INVALID, None, 'INVALID STATUS'), same_host)
                self.assertEqual(v.assessment.level, pr.NOT_READY)

    def test_invalid_then_lower_sequence_stays_invalid(self):
        clock, link = self.model(False)
        link.update(self.msg('state_ready', 42), 0.0)
        link.update(b'junk', 0.1)
        v = link.update(self.msg('state_ready', 41), 0.2)
        self.assertEqual((v.link, v.payload), (pr.INVALID, None))

    def test_invalid_then_a_genuinely_newer_sequence_recovers_with_that_payload(self):
        for same_host in (True, False):
            clock, link = self.model(same_host)
            clock.t = 10.0
            link.update(self.msg('state_ready', 42, mono=clock.t), clock.t)
            link.update(b'junk', clock.t + 0.1)
            link.update(self.msg('state_ready', 42, mono=clock.t), clock.t + 0.2)
            v = link.update(self.msg('state_playing', 43, mono=clock.t + 0.3), clock.t + 0.3)
            self.assertEqual((v.link, v.payload['seq'], v.assessment.headline), (pr.LIVE, 43, 'PLAYING'), same_host)

    def test_repeated_invalid_messages_keep_the_history_and_the_verdict(self):
        clock, link = self.model(False)
        link.update(self.msg('state_playing', 43), 0.0)
        for i in range(6):
            self.assertEqual(link.update(b'x' * (i + 1), 0.1 + i).link, pr.INVALID)
        self.assertEqual(link.update(self.msg('state_playing', 43), 7.0).link, pr.INVALID)
        self.assertEqual(link.update(self.msg('state_playing', 44), 7.1).link, pr.LIVE)

    def test_stale_duplicates_stay_stale_and_expiry_still_works(self):
        clock, link = self.model(False)
        link.update(self.msg('state_playing', 5), 0.0)
        v = link.update(self.msg('state_playing', 5), 3.0)
        self.assertEqual((v.link, v.assessment.headline), (pr.STALE, 'CONNECTION LOST'))
        self.assertEqual(v.payload['seq'], 5, 'the last accepted state may be shown only as last known')

    def test_new_application_instance_replaces_the_accepted_payload_with_a_lower_sequence(self):
        clock, link = self.model(False)
        link.update(self.msg('state_playing', 500, inst='a' * 32), 0.0)
        v = link.update(self.msg('state_ready', 1, inst='b' * 32), 0.5)
        self.assertEqual((v.link, v.note, v.payload['playback']['state'], v.payload['app']['instance'][0]), (pr.LIVE, 'new application instance', 'ready', 'b'))

    def test_same_host_monotonic_check_is_still_applied(self):
        clock, link = self.model(True)
        clock.t = 100.0
        self.assertEqual(link.update(self.msg('state_ready', 1, mono=40.0), 100.0).link, pr.STALE)
        self.assertEqual(link.update(self.msg('state_ready', 2, mono=100.1), 100.1).link, pr.LIVE)

    def test_lifecycle_shutdown_message_and_duplicates(self):
        clock, link = self.model(False)
        link.update(self.msg('state_ready', 8), 0.0)
        v = link.update(self.msg('shutdown', 9), 0.1)
        self.assertEqual((v.link, v.payload['app']['lifecycle']), (pr.SHUTDOWN, 'shutting_down'))
        v = link.update(self.msg('state_ready', 8), 0.2)       # an older operational message must not undo it
        self.assertEqual((v.link, v.payload['app']['lifecycle']), (pr.SHUTDOWN, 'shutting_down'))
        self.assertEqual(link.update(self.msg('state_ready', 1, inst='c' * 32), 0.3).link, pr.LIVE)

    def test_missing_file_while_invalid_is_not_a_live_indication_and_recovery_needs_a_newer_message(self):
        clock, link = self.model(False)
        link.update(self.msg('state_ready', 3), 0.0)
        link.update(b'junk', 0.1)
        v = link.update(None, 0.2)
        self.assertEqual((v.link, v.payload), (pr.STALE, None))
        self.assertEqual(link.update(self.msg('state_ready', 3), 0.3).link, pr.INVALID)
        self.assertEqual(link.update(self.msg('state_ready', 4), 0.4).link, pr.LIVE)
