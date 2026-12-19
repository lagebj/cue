"""Source events -> import -> activation against the REAL CueApp state machine (simulated devices/players)."""
import contextlib
import json
import os
import threading
import time
import unittest

from cue.app import CueApp
from cue.ingest import Ingest
from cue.state import State
from cue.usb import Scan, Source
from tests.helpers import FakePlayer, TempDirCase, make_wav, needs_media
from tests.rig import Rig, StubValidator, setlist


class FakeProvider:
    """Simulated removable media: identity -> directory. Counts opens."""
    def __init__(self):
        self.devices: dict[str, str] = {}
        self.opens = []

    def scan(self):
        return Scan([Source(i, f'/dev/fake-{n}', 'vfat', f'LABEL{n}') for n, i in enumerate(sorted(self.devices))])

    @contextlib.contextmanager
    def open(self, source):
        self.opens.append(source.identity)
        yield self.devices[source.identity]


def wait_for(cond, timeout=10):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if cond():
            return True
        time.sleep(0.02)
    return False


class IngestRig(Rig):
    def setUp(self):
        super().setUp()
        self.player = FakePlayer()
        self.app = CueApp(self.player)
        self.provider = FakeProvider()
        self.ingest = Ingest(self.app, self.store, self.importer, self.provider, poll_interval=0.02, import_timeout=30)
        self.addCleanup(self.ingest.stop)

    def insert(self, ident, files):
        self.provider.devices[ident] = self.source(files)

    def settle(self):
        self.ingest.scan_once()
        self.ingest.process()


class AutomaticImportTests(IngestRig):
    def test_device_present_at_startup_is_imported_and_activated_without_playback(self):
        self.insert('uuid:A', setlist(1, 3))
        self.settle()
        s = self.app.snapshot()
        self.assertEqual((s.state, s.position, s.total), (State.READY, 1, 3))
        self.assertEqual(s.import_status.state, 'activated')
        self.assertEqual(self.player.plays, [])                       # inserting a USB never starts audio
        self.assertEqual(s.setlist_id, self.store.state.active)

    def test_duplicate_notifications_do_not_repeat_the_import(self):
        self.insert('uuid:A', setlist(1))
        for _ in range(5):
            self.settle()
        self.assertEqual(self.provider.opens, ['uuid:A'])

    def test_failed_import_is_not_retried_until_reinsertion_or_reload(self):
        bad = setlist(1)
        bad['01_track0.wav'] = b'BAD' + b'x' * 50
        self.insert('uuid:A', bad)
        self.settle()
        self.settle()
        self.assertEqual(self.app.snapshot().import_status.state, 'failed')
        self.assertEqual(len(self.provider.opens), 1)
        self.ingest.rescan()
        self.ingest.process()
        self.assertEqual(len(self.provider.opens), 2)

    def test_identical_reinsertion_does_not_reset_the_current_cue(self):
        self.insert('uuid:A', setlist(1, 3))
        self.settle()
        self.app.execute('next')
        sid = self.app.snapshot().setlist_id
        del self.provider.devices['uuid:A']
        self.settle()
        self.insert('uuid:B', setlist(1, 3))                          # different stick, same content
        self.settle()
        s = self.app.snapshot()
        self.assertEqual((s.position, s.setlist_id, s.import_status.state), (2, sid, 'unchanged'))

    def test_new_content_resets_to_first_cue_and_keeps_previous(self):
        self.insert('uuid:A', setlist(1, 3))
        self.settle()
        first = self.store.state.active
        self.app.execute('next')
        del self.provider.devices['uuid:A']
        self.settle()
        self.insert('uuid:A', setlist(2, 2))
        self.settle()
        s = self.app.snapshot()
        self.assertEqual((s.position, s.total), (1, 2))
        self.assertEqual(self.store.state.previous, first)
        self.assertTrue(s.storage.previous_id)

    def test_multiple_sources_are_ambiguous_nothing_imported_then_recovers(self):
        self.insert('uuid:A', setlist(1))
        self.insert('uuid:B', setlist(2))
        self.settle()
        self.assertEqual(self.provider.opens, [])
        self.assertEqual(self.app.snapshot().import_status.state, 'ambiguous')
        self.assertEqual(self.app.snapshot().state, State.EMPTY)
        del self.provider.devices['uuid:B']
        self.settle()
        self.assertEqual(self.provider.opens, ['uuid:A'])
        self.assertEqual(self.app.snapshot().state, State.READY)

    def test_removal_after_import_does_not_affect_active_setlist_or_restart(self):
        self.insert('uuid:A', setlist(1))
        self.settle()
        del self.provider.devices['uuid:A']
        self.settle()
        self.assertEqual(self.app.snapshot().state, State.READY)
        cue = self.app.snapshot().filename
        self.assertTrue(os.path.isfile(os.path.join(self.cache_dir, 'generations', self.store.state.active, 'audio', cue)))
        # "reboot": a new app restores the committed setlist from local storage with no source present
        self.reopen()
        app2 = CueApp(FakePlayer())
        app2.load_setlist(self.store.load_discovery(self.store.state.active), self.store.state.active)
        self.assertEqual(app2.snapshot().state, State.READY)
        self.assertEqual(app2.player.plays, [])

    def test_failed_import_does_not_advance_or_reset_cue(self):
        self.insert('uuid:A', setlist(1, 3))
        self.settle()
        self.app.execute('next')
        bad = setlist(2)
        bad['01_track0.wav'] = b'BAD'
        del self.provider.devices['uuid:A']
        self.settle()
        self.insert('uuid:B', bad)
        self.settle()
        s = self.app.snapshot()
        self.assertEqual((s.state, s.position, s.import_status.state), (State.READY, 2, 'failed'))
        self.assertIn('track0', s.import_status.detail)

    def test_removal_during_import_cancels_and_preserves_active(self):
        self.insert('uuid:A', setlist(1))
        self.settle()
        active = self.store.state.active
        del self.provider.devices['uuid:A']
        self.settle()
        self.insert('uuid:B', setlist(2, 3))
        self.faults.hooks['during_copy'] = lambda: self.provider.devices.pop('uuid:B') and self.ingest.scan_once()
        self.ingest.scan_once()
        self.ingest.process()
        self.assertEqual(self.app.snapshot().import_status.state, 'cancelled')
        self.assertEqual(self.store.state.active, active)
        self.assertEqual(self.listing('staging'), [])

    def test_source_access_failure_is_reported(self):
        from cue.usb import SourceError

        class Denied(FakeProvider):
            @contextlib.contextmanager
            def open(self, source):
                raise SourceError('mounted read-write')
                yield
        self.ingest.provider = Denied()
        self.ingest.provider.devices['uuid:A'] = self.source(setlist(1))
        self.settle()
        s = self.app.snapshot().import_status
        self.assertEqual(s.state, 'failed')
        self.assertIn('read-write', s.detail)


class ActivationBoundaryTests(IngestRig):
    def start_playing(self):
        self.insert('uuid:A', setlist(1, 3))
        self.settle()
        self.app.execute('go')
        self.assertTrue(self.app.playback_active)
        return self.store.state.active

    def finish_playback(self):
        self.app.execute('stop')
        self.app.on_playback_event('stopped', self.app.engine.generation)
        self.assertFalse(self.app.playback_active)

    def test_insertion_during_playback_waits_then_activates_automatically_when_idle(self):
        active = self.start_playing()
        del self.provider.devices['uuid:A']
        self.settle()
        self.insert('uuid:B', setlist(2, 2))
        self.ingest.scan_once()
        t = threading.Thread(target=self.ingest.process)
        t.start()
        self.assertTrue(wait_for(lambda: self.app.snapshot().import_status.state == 'waiting'))
        self.assertEqual(self.listing('staging'), [])                  # no staging I/O during playback
        self.assertEqual(self.store.state.active, active)
        self.assertTrue(self.app.playback_active)                      # playback never interrupted
        self.finish_playback()
        t.join(15)
        s = self.app.snapshot()
        self.assertEqual(s.import_status.state, 'activated')           # no terminal command needed
        self.assertNotEqual(self.store.state.active, active)
        self.assertIsNone(self.ingest.pending)
        self.assertEqual((s.state, s.position, s.total), (State.READY, 1, 2))
        self.assertEqual(self.player.plays.__len__(), 1)

    def test_activate_is_refused_during_playback_and_pending_is_kept(self):
        self.start_playing()
        self.insert('uuid:B', setlist(2, 2))
        # import finished while idle, then GO races ahead of activation: activation must be refused
        res = self.importer.run(self.provider.devices['uuid:B'])
        self.ingest.pending = res.candidate
        self.assertIn('refused', self.ingest.activate_pending())
        self.assertIsNotNone(self.ingest.pending)
        self.assertEqual(self.app.snapshot().total, 3)
        self.finish_playback()
        self.assertIn('activated', self.ingest.activate_pending())

    def test_go_wins_the_race_over_a_ready_import(self):
        self.insert('uuid:A', setlist(1, 3))
        self.settle()
        res = self.importer.run(self.source(setlist(2, 2)))
        self.app.execute('go')                                         # operator GO lands first
        self.assertFalse(self.ingest._activate(res.candidate))
        self.assertEqual(self.ingest.pending, res.candidate)
        self.assertEqual(self.app.snapshot().total, 3)
        self.assertTrue(self.app.playback_active)
        self.assertEqual(self.app.snapshot().import_status.state, 'pending')
        self.finish_playback()                                         # the next idle moment applies it
        self.ingest.process()
        s = self.app.snapshot()
        self.assertEqual((s.state, s.position, s.total, s.import_status.state), (State.READY, 1, 2, 'activated'))
        self.assertEqual(len(self.player.plays), 1)                    # activation never starts audio
        self.assertIsNone(self.ingest.pending)

    def test_activation_wins_the_race_then_go_plays_cue_one_of_the_new_setlist(self):
        self.insert('uuid:A', setlist(1, 3))
        self.settle()
        res = self.importer.run(self.source(setlist(2, 2)))
        self.assertTrue(self.ingest._activate(res.candidate))          # activation first (serialised by the app)
        self.assertEqual(self.app.snapshot().total, 2)
        self.assertTrue(self.app.execute('go').accepted)
        self.assertIn(self.store.state.active, self.player.plays[0][1])

    def test_failed_idle_activation_keeps_the_active_setlist_and_does_not_loop(self):
        self.insert('uuid:A', setlist(1, 3))
        self.settle()
        res = self.importer.run(self.source(setlist(2, 2)))

        def boom(c):
            raise RuntimeError('disk')
        self.importer.activate = boom
        self.assertFalse(self.ingest._activate(res.candidate))
        self.assertEqual(self.app.snapshot().import_status.state, 'failed')
        self.assertEqual(self.app.snapshot().total, 3)
        self.ingest.process()
        self.assertEqual(self.ingest._q.qsize(), 0)

    def test_identical_content_keeps_the_current_cue_position(self):
        self.insert('uuid:A', setlist(1, 3))
        self.settle()
        self.app.execute('next')
        self.provider.devices.clear()
        self.settle()
        self.insert('uuid:A2', setlist(1, 3))
        self.settle()
        self.assertEqual((self.app.snapshot().import_status.state, self.app.snapshot().position), ('unchanged', 2))

    def test_natural_completion_activates_a_pending_setlist_without_playing(self):
        self.start_playing()
        res = self.importer.run(self.source(setlist(2, 2)))
        self.ingest.pending = res.candidate
        gen = self.app.engine.generation
        self.app.on_playback_event('started', gen)
        self.app.on_playback_event('ended', gen)
        self.ingest.process()                                          # worker handles the idle marker
        s = self.app.snapshot()
        self.assertEqual((s.state, s.position, s.total), (State.READY, 1, 2))
        self.assertIsNone(self.ingest.pending)
        self.assertEqual(len(self.player.plays), 1)

    def test_new_insertion_supersedes_a_pending_candidate_without_leaking_space(self):
        self.start_playing()
        r1 = self.importer.run(self.source(setlist(2, 2)))
        self.ingest.pending = r1.candidate
        del self.provider.devices['uuid:A']
        self.insert('uuid:C', setlist(3, 2))
        self.finish_playback()
        self.settle()
        self.assertEqual(self.app.snapshot().import_status.state, 'activated')
        self.assertIsNone(self.ingest.pending)
        self.assertEqual(self.listing('staging'), [])
        self.assertEqual(len(self.listing('generations')), 2)


@needs_media
class LocalPlaybackTests(TempDirCase):
    """REAL mpv (null audio) plays the cached copy after the source is gone."""
    def test_playback_uses_committed_cache_after_source_removal(self):
        from cue.cache import CacheStore
        from cue.config import AudioConfig, CacheConfig
        from cue.importer import Importer
        from cue.playback import MpvPlayer
        from cue.validate import Validator
        src = os.path.join(self.tmp, 'usb')
        os.mkdir(src)
        make_wav(os.path.join(src, '01_a.wav'), 0.3)
        make_wav(os.path.join(src, '02_b.wav'), 0.3, 660)
        cache = os.path.join(self.tmp, 'cache')
        store = CacheStore(cache, CacheConfig(cache, 64 << 20, 16 << 20, 0, 1))
        store.open()
        self.addCleanup(store.close)
        imp = Importer(store, Validator(), ('wav', 'flac', 'mp3'))
        res = imp.run(src)
        self.assertEqual(res.outcome, 'ready', res.reason)
        app = CueApp()
        player = MpvPlayer(AudioConfig('null_sink'), app.on_playback_event)
        self.addCleanup(player.close)
        app.attach_player(player)
        self.assertTrue(app.activate_setlist(lambda: imp.activate(res.candidate), res.fingerprint))
        import shutil
        shutil.rmtree(src)                                              # USB removed
        self.assertEqual(app.snapshot().state, State.READY)
        app.execute('go')
        self.assertTrue(wait_for(lambda: app.snapshot().state == State.READY and app.snapshot().position == 2, 15),
                        app.snapshot())
        self.assertTrue(app.snapshot().filename.startswith('02_'))


if __name__ == '__main__':
    unittest.main()


class FailedImportVisibilityTests(IngestRig):
    """M5: a rejected stick must stay visible after it is removed, while the old cache keeps playing."""

    def payload(self):
        from cue import contract
        return contract.build(self.app.snapshot(), version='t', instance='i' * 32, lifecycle='operational',
                              seq=1, mono=1.0, interval=0.25)

    def bad_stick(self):
        bad = setlist(9)
        bad['01_track0.wav'] = b'BAD' + b'x' * 50
        return bad

    def test_rejected_import_with_older_cache_survives_removal_and_is_cleared_by_success(self):
        self.insert('uuid:A', setlist(1, 3))
        self.settle()
        good = self.app.snapshot().setlist_id
        del self.provider.devices['uuid:A']
        self.settle()
        self.insert('uuid:B', self.bad_stick())
        self.settle()
        out = self.payload()['import']
        self.assertEqual((out['last_outcome']['result'], out['last_outcome']['previous_setlist_retained']), ('failed', True))
        self.assertEqual(self.app.snapshot().setlist_id, good, 'the old cache stays active')
        del self.provider.devices['uuid:B']                              # the failed stick is pulled
        self.settle()
        after = self.payload()
        self.assertEqual(after['import']['last_outcome']['result'], 'failed', 'removal must not hide the failure')
        self.assertTrue(after['import']['errors'])
        self.assertTrue(after['setlist']['confirmed_this_session'], 'the active setlist was activated by an import this run')
        self.assertEqual(self.player.plays, [])
        self.insert('uuid:C', setlist(1, 3))                              # identical valid content: confirmed
        self.settle()
        again = self.payload()
        self.assertEqual((again['import']['last_outcome']['result'], again['import']['errors']), ('unchanged', []))
        self.assertTrue(again['setlist']['confirmed_this_session'])

    def test_successful_replacement_clears_the_failure(self):
        self.insert('uuid:A', setlist(1, 3))
        self.settle()
        del self.provider.devices['uuid:A']
        self.insert('uuid:B', self.bad_stick())
        self.settle()
        self.assertFalse(self.payload()['import']['last_outcome']['ok'])
        del self.provider.devices['uuid:B']
        self.insert('uuid:C', setlist(2, 2))
        self.settle()
        p = self.payload()
        self.assertEqual((p['import']['last_outcome']['result'], p['setlist']['cues'], p['import']['errors']), ('activated', 2, []))


class PathLeakingValidationTests(IngestRig):
    """The decoder's text names internal paths (as ffprobe/ffmpeg do): status shows the filename, journal the detail."""

    class validator_class(StubValidator):
        def validate(self, cue):
            from cue.validate import ValidationResult
            with open(cue.path, 'rb') as f:
                ok = f.read(3) != b'BAD'
            return ValidationResult(cue.filename, ok, 0.1 if ok else None,
                                    None if ok else f'ffprobe: {cue.path}: Invalid data found when processing input')

    def test_status_names_the_file_not_the_path_and_the_journal_keeps_the_detail(self):
        from cue import contract
        self.insert('uuid:A', setlist(1, 3))
        self.settle()
        del self.provider.devices['uuid:A']
        self.settle()
        bad = setlist(9)
        bad['01_track0.wav'] = b'BAD' + b'x' * 50
        self.insert('uuid:B', bad)
        with self.assertLogs('cue', 'ERROR') as logs:
            self.settle()
        p = contract.build(self.app.snapshot(), version='t', instance='i' * 32, lifecycle='operational', seq=1, mono=1.0, interval=0.25)
        text = json.dumps(p)
        self.assertIn('01_track0.wav', p['import']['errors'][0])
        self.assertIn('audio validation failed', p['import']['errors'][0])
        for leak in (self.tmp, 'staging', 'ffprobe', '/'):
            self.assertNotIn(leak, text)
        journal = [r.fields for r in logs.records if r.getMessage() == 'audio_invalid']
        self.assertEqual(len(journal), 1)
        self.assertEqual(journal[0]['filename'], '01_track0.wav')
        self.assertIn('ffprobe: /', journal[0]['detail'])
