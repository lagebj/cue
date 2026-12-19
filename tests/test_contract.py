"""Operational state contract: projection of the real Snapshot (SIMULATED player, no files)."""
import dataclasses
import json
import os
import re
import unittest

from cue import contract
from cue.presentation import ATTENTION, LIVE, NOT_READY, READY, decode
from cue.state import State
from cue.status import AudioStatus, ImportStatus
from tests import status_scenarios as sc

if os.environ.get('CUE_UPDATE_FIXTURES'):
    sc.write_fixtures()

EXPECTED = {   # fixture -> (headline, readiness level) as the shared presentation model must decide
    'normal_operation': ('READY', READY), 'state_ready': ('READY', READY), 'state_ready_middle_cue': ('READY', READY),
    'state_empty': ('NO SETLIST', NOT_READY), 'state_starting': ('STARTING', READY), 'state_playing': ('PLAYING', READY),
    'state_stopping': ('STOPPING', READY), 'state_complete': ('SET COMPLETE', ATTENTION), 'state_error': ('ERROR', NOT_READY),
    'audio_missing': ('NOT READY', NOT_READY), 'audio_ambiguous': ('NOT READY', NOT_READY),
    'controller_missing': ('READY: CHECK WARNINGS', ATTENTION), 'import_in_progress': ('READY', READY),
    'pending_setlist': ('PLAYING', ATTENTION), 'failed_import_retained': ('READY: CHECK WARNINGS', ATTENTION),
    'startup': ('STARTING UP', NOT_READY), 'shutdown': ('CUE SHUTTING DOWN', NOT_READY),
    'unicode_filenames': ('READY', READY), 'restored_after_restart': ('READY', READY),
    'failed_import_cleared': ('READY', READY),
}


def build(name, **kw):
    snap, lifecycle = sc.scenarios()[name]
    return sc.payload(snap, lifecycle, **kw)


class FixtureTests(unittest.TestCase):
    def test_fixtures_match_the_live_contract(self):
        self.assertEqual(set(sc.scenarios()), set(EXPECTED), 'every scenario needs an expected presentation')
        for name in sc.scenarios():
            with open(sc.fixture_path(name), encoding='utf-8') as f:
                self.assertEqual(json.load(f), build(name), f'{name}: regenerate with CUE_UPDATE_FIXTURES=1 if intended')

    def test_every_fixture_decodes_and_is_interpreted_deterministically(self):
        from cue.presentation import StatusLink
        for name, (headline, level) in EXPECTED.items():
            with open(sc.fixture_path(name), 'rb') as f:
                raw = f.read()
            payload, link, why = decode(raw)
            self.assertIsNone(link, f'{name}: {why}')
            view = StatusLink(same_host=False, clock=lambda: 0.0).update(raw, 0.0)
            expect_link = 'shutdown' if name == 'shutdown' else LIVE
            self.assertEqual(view.link, expect_link, name)
            self.assertEqual((view.assessment.headline, view.assessment.level), (headline, level), name)


class PlaybackContractTests(unittest.TestCase):
    def test_schema_and_runtime_identity(self):
        p = build('normal_operation')
        self.assertEqual((p['schema'], p['schema_version']), ('cue.status', 1))
        self.assertEqual((p['app']['instance'], p['seq'], p['mono'], p['app']['lifecycle']), (sc.INSTANCE, 42, 1000.0, 'operational'))

    def test_playback_fields_and_neighbours(self):
        pb = build('state_ready_middle_cue')['playback']
        self.assertEqual((pb['state'], pb['armed'], pb['position'], pb['total']), ('ready', True, 2, 3))
        self.assertEqual((pb['previous_filename'], pb['filename'], pb['next_filename']), ('01_Intro.wav', '02_Song.flac', '03_Outro.mp3'))
        first = build('state_ready')['playback']
        self.assertIsNone(first['previous_filename'])
        self.assertEqual(first['go'], {'available': True, 'reason': None})

    def test_progress_is_an_estimate_with_elapsed_and_remaining(self):
        pb = build('state_playing')['playback']
        self.assertEqual((pb['state'], pb['session'], pb['progress']), ('playing', 2, 0.4))
        self.assertAlmostEqual(pb['elapsed'], 12.0)
        self.assertAlmostEqual(pb['remaining'], 18.0)
        self.assertTrue(pb['progress_is_estimate'])
        self.assertFalse(pb['armed'])
        self.assertFalse(pb['go']['available'])

    def test_stop_rearms_and_never_reports_paused(self):
        app = sc.make_app()
        sc.playing(app)
        app.execute('stop')
        self.assertEqual(sc.payload(app.snapshot(), 'operational')['playback']['state'], 'stopping')
        app.on_playback_event('stopped', app.snapshot().session if app.snapshot().session else app.engine.generation)
        pb = sc.payload(app.snapshot(), 'operational')['playback']
        self.assertEqual((pb['state'], pb['position'], pb['armed']), ('ready', 1, True))
        self.assertNotIn('paused', json.dumps(build('state_stopping')).lower())

    def test_complete_does_not_present_the_final_cue_as_armed(self):
        pb = build('state_complete')['playback']
        self.assertEqual((pb['state'], pb['armed'], pb['next_filename']), ('complete', False, None))
        self.assertFalse(pb['go']['available'])

    def test_error_reports_the_error_and_no_go(self):
        pb = build('state_error')['playback']
        self.assertEqual(pb['state'], 'error')
        self.assertIn('mpv exited', pb['error'])
        self.assertFalse(pb['go']['available'])

    def test_audio_missing_blocks_go_while_the_engine_stays_ready(self):
        p = build('audio_missing')
        self.assertEqual(p['playback']['state'], 'ready')
        self.assertEqual(p['playback']['go'], {'available': False, 'reason': 'audio output unavailable'})
        self.assertTrue(p['audio']['missing'])

    def test_lifecycle_go_reasons(self):
        self.assertFalse(build('startup')['playback']['go']['available'])
        self.assertFalse(build('shutdown')['playback']['go']['available'])

    def test_navigation_and_reset_are_reflected(self):
        app = sc.make_app()
        app.execute('next'); app.execute('next')
        self.assertEqual(sc.payload(app.snapshot(), 'operational')['playback']['position'], 3)
        app.execute('previous')
        self.assertEqual(sc.payload(app.snapshot(), 'operational')['playback']['position'], 2)
        app.execute('reset')
        pb = sc.payload(app.snapshot(), 'operational')['playback']
        self.assertEqual((pb['position'], pb['previous_filename']), (1, None))


class SetlistAndImportContractTests(unittest.TestCase):
    def test_cached_setlist_origin_and_previous_generation(self):
        s = build('normal_operation')['setlist']
        self.assertEqual((s['origin'], s['cues'], s['valid'], s['previous_available']), ('cache', 3, True, True))
        self.assertEqual(s['id'], sc.SETLIST_ID)

    def test_development_source_and_empty(self):
        app = sc.make_app(cached=False)
        self.assertEqual(sc.payload(app.snapshot(), 'operational')['setlist']['origin'], 'development_source')
        e = build('state_empty')['setlist']
        self.assertEqual((e['origin'], e['valid'], e['cues']), ('none', False, 0))

    def test_import_progress(self):
        i = build('import_in_progress')['import']
        self.assertEqual((i['state'], i['phase'], i['in_progress'], i['progress'], i['current']),
                         ('copying', 'copying', True, 0.4, '02_Song.flac'))

    def test_pending_activation_while_playing(self):
        p = build('pending_setlist')
        self.assertTrue(p['import']['pending'])
        self.assertEqual(p['playback']['state'], 'playing')

    def test_failed_import_with_retained_cache_survives_removal_and_idle(self):
        i = build('failed_import_retained')['import']
        self.assertEqual(i['state'], 'idle')                       # the importer is idle again ...
        self.assertEqual((i['last_outcome']['result'], i['last_outcome']['ok'],
                          i['last_outcome']['previous_setlist_retained']), ('failed', False, True))   # ... the failure is not hidden
        self.assertIn('cannot be decoded', i['errors'][0])
        self.assertTrue(build('failed_import_retained')['setlist']['valid'])
        self.assertFalse(build('failed_import_retained')['setlist']['confirmed_this_session'])

    def test_successful_or_identical_import_clears_the_failure(self):
        for result in ('activated', 'unchanged'):
            app = sc.make_app()
            app.set_import_status(ImportStatus('failed', 'bad'))
            app.set_import_status(ImportStatus(result, 'ok'))
            i = sc.payload(app.snapshot(), 'operational')
            self.assertTrue(i['import']['last_outcome']['ok'], result)
            self.assertEqual(i['import']['errors'], [])
            self.assertTrue(i['setlist']['confirmed_this_session'])

    def test_restart_forgets_outcome_and_does_not_claim_confirmation(self):
        p = build('restored_after_restart')
        self.assertIsNone(p['import']['last_outcome'])
        self.assertFalse(p['setlist']['confirmed_this_session'])

    def test_failure_without_any_setlist_is_not_reported_as_retained(self):
        app = sc.make_app(names=())
        app.set_import_status(ImportStatus('failed', 'bad'))
        self.assertFalse(sc.payload(app.snapshot(), 'operational')['import']['last_outcome']['previous_setlist_retained'])

    def test_ambiguous_and_empty_sources_are_outcomes_not_successes(self):
        for result in ('ambiguous', 'empty', 'cancelled'):
            app = sc.make_app()
            app.set_import_status(ImportStatus(result, 'why'))
            app.set_import_status(ImportStatus('removed'))
            o = sc.payload(app.snapshot(), 'operational')['import']['last_outcome']
            self.assertEqual((o['result'], o['ok']), (result, False))


class PeripheralContractTests(unittest.TestCase):
    def test_audio_states(self):
        self.assertEqual(build('normal_operation')['audio']['interface'], 'iD4')
        a = build('audio_ambiguous')['audio']
        self.assertEqual((a['state'], a['ambiguous'], a['missing'], a['interfaces']), ('ambiguous', True, False, ['iD4', 'UMC1820']))
        n = sc.make_app(audio=None).snapshot()
        self.assertEqual(sc.payload(dataclasses.replace(n, audio=AudioStatus('null', 'explicit', 'null audio output')), 'operational')['audio']['null_output'], True)
        self.assertEqual(sc.payload(sc.make_app(audio=None).snapshot(), 'operational')['audio']['state'], 'unknown')

    def test_controller_states_are_independent_of_playback(self):
        c = build('controller_missing')
        self.assertEqual((c['controller']['configured'], c['controller']['available']), (True, False))
        self.assertEqual(c['playback']['state'], 'ready')
        none = sc.payload(sc.make_app(controller=None).snapshot(), 'operational')['controller']
        self.assertEqual((none['configured'], none['state']), (False, 'none'))

    def test_last_controller_command(self):
        from cue.status import ControllerStatus
        app = sc.make_app()
        app.set_controller_status(ControllerStatus('ready', None, 'x', 'Pedal', 'GO', False))
        c = sc.payload(app.snapshot(), 'operational')['controller']
        self.assertEqual((c['last_command'], c['last_accepted']), ('GO', False))

    def test_storage(self):
        s = build('normal_operation')['storage']
        self.assertEqual((s['cache_usage_bytes'], s['cache_capacity_bytes'], s['free_bytes']), (3 * 2**30, 20 * 2**30, 80 * 2**30))


class BoundsAndPrivacyTests(unittest.TestCase):
    def test_unicode_control_characters_and_undecodable_names_are_valid_json(self):
        names = ('01_\udcff\udcfe.wav', '02_\ud800.wav', '03_\x00\x07\x1b[2J\r\n.wav')
        app = sc.make_app(names=names)
        app.execute('next'); app.execute('next')
        snap = app.snapshot()
        data = contract.message(snap, version='v', instance='i' * 32, lifecycle='operational', seq=1, mono=1.0, interval=0.25)
        parsed = json.loads(data.decode('ascii'))                    # strict, ASCII-only
        self.assertEqual(parsed['playback']['previous_filename'], '02_\ufffd.wav')   # lone surrogate -> U+FFFD
        self.assertEqual(parsed['playback']['filename'], '03_\x00\x07\x1b[2J\r\n.wav')   # lossless; consumers sanitise

    def test_message_is_bounded_even_for_hostile_input(self):
        huge = '\U0001F3B5' * 5000
        names = tuple(huge + str(i) for i in range(3))
        app = sc.make_app(names=names, warnings=[huge] * 50)
        app.set_import_status(ImportStatus('failed', huge))
        from cue.status import ControllerStatus
        app.set_controller_status(ControllerStatus('error', huge, huge, huge))
        app.set_audio_status(AudioStatus('ambiguous', 'auto_usb', huge, interfaces=(huge,) * 30))
        app.set_storage(sc.storage(warnings=(huge,) * 30))
        data = contract.message(app.snapshot(), version=huge, instance='i' * 32, lifecycle='operational', seq=1, mono=1.0, interval=0.25)
        self.assertLessEqual(len(data), contract.MAX_BYTES)
        self.assertEqual(json.loads(data)['schema_version'], 1)

    def test_typical_message_is_small(self):
        for name in sc.scenarios():
            self.assertLess(len(json.dumps(build(name))), 4096, name)

    def test_no_absolute_paths_serials_or_secrets(self):
        for name in sc.scenarios():
            text = json.dumps(build(name))
            self.assertNotIn('/srv/cue', text, name)
            self.assertNotRegex(text, r'"/[A-Za-z]', name)
            self.assertNotIn('serial', text.lower(), name)

    def test_all_engine_states_have_a_scenario(self):
        seen = {sc.payload(*sc.scenarios()[n])['playback']['state'] for n in sc.scenarios()}
        self.assertEqual(seen, {s.value for s in State})

    def test_encoder_rejects_non_finite_numbers(self):
        with self.assertRaises(ValueError):
            contract.encode({'x': float('nan')})


if __name__ == '__main__':
    unittest.main()
