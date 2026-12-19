"""Scenarios that drive the REAL CueApp (simulated player) into each operational situation.

They feed both the golden fixtures in tests/fixtures/status/ (regenerate deliberately with
CUE_UPDATE_FIXTURES=1 python3 -m unittest tests.test_contract) and the contract tests. All data is SIMULATED.
"""
import dataclasses
import json
import os

from cue import contract
from cue.app import CueApp
from cue.setlist import Cue, Discovery
from cue.status import AudioStatus, ControllerStatus, ImportStatus, StorageStatus
from tests.helpers import FakePlayer

FIXTURES = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'fixtures', 'status')
INSTANCE = '0123456789abcdef0123456789abcdef'
SETLIST_ID = 'a3f1c2d4e5b6978801234567890abcdef0123456789abcdef0123456789abcd'
NAMES = ('01_Intro.wav', '02_Song.flac', '03_Outro.mp3')


def discovery(names=NAMES, warnings=()):
    return Discovery('/srv/cue/src', tuple(Cue(n, '/srv/cue/src/' + n, None, 30.0) for n in names), tuple(warnings))


def storage(**kw):
    base = dict(active_id=SETLIST_ID, previous_id='b' * 64, usage=3 * 2**30, max_total=20 * 2**30, free=80 * 2**30)
    base.update(kw)
    return StorageStatus(**base)


def make_app(names=NAMES, audio='ready', controller='ready', cached=True, **kw):
    """An operational appliance with a cached setlist, a ready USB interface and a ready controller."""
    app = CueApp(FakePlayer())
    if names:
        app.load_setlist(discovery(names, kw.get('warnings', ())), SETLIST_ID if cached else None)
    app.set_storage(storage())
    if audio == 'ready':
        app.set_audio_status(AudioStatus('ready', 'auto_usb', 'USB interface iD4 (2708:0002) -> alsa/hw:CARD=iD4',
                                         'alsa/hw:CARD=iD4', 'iD4', ('iD4',)))
    elif audio == 'unavailable':
        app.set_audio_status(AudioStatus('unavailable', 'auto_usb', 'no USB audio playback interface connected'))
    elif audio == 'indeterminate':
        # the resolver text names a /proc path and a kernel error: neither may reach the published status
        app.set_audio_status(AudioStatus('unavailable', 'auto_usb',
                                         'cannot inspect ALSA devices (Input/output error: /proc/asound/card1/id)',
                                         indeterminate=True))
    elif audio == 'ambiguous':
        app.set_audio_status(AudioStatus('ambiguous', 'auto_usb', 'several USB audio interfaces connected (iD4, UMC1820)',
                                         interfaces=('iD4', 'UMC1820')))
    if controller == 'ready':
        app.set_controller_status(ControllerStatus('ready', None, '04b3:3108', 'SEMICO USB Keyboard (04b3:3108)'))
    elif controller == 'disconnected':
        app.set_controller_status(ControllerStatus('disconnected', 'no matching device', '04b3:3108'))
    return app


def go(app):
    app.execute('go')
    return app


def playing(app, progress=0.4):
    go(app)
    app.on_playback_event('started', app.snapshot().session)
    return dataclasses.replace(app.snapshot(), progress=progress)


def scenarios():
    """name -> (snapshot, lifecycle)"""
    s = {}
    op = 'operational'
    s['normal_operation'] = (make_app().snapshot(), op)
    s['state_empty'] = (make_app(names=()).snapshot(), op)
    s['state_ready'] = (make_app().snapshot(), op)
    a = make_app(); a.execute('next')
    s['state_ready_middle_cue'] = (a.snapshot(), op)
    s['state_starting'] = (go(make_app()).snapshot(), op)
    s['state_playing'] = (playing(make_app()), op)
    a = make_app(); playing(a); a.execute('stop')
    s['state_stopping'] = (a.snapshot(), op)
    a = make_app(names=NAMES[:1]); playing(a); a.on_playback_event('ended', a.snapshot().session)
    s['state_complete'] = (a.snapshot(), op)
    a = make_app(); go(a); a.on_playback_event('error', a.snapshot().session, 'mpv exited before IPC was available (exit 2)')
    s['state_error'] = (a.snapshot(), op)
    s['audio_missing'] = (make_app(audio='unavailable').snapshot(), op)
    s['audio_ambiguous'] = (make_app(audio='ambiguous').snapshot(), op)
    s['audio_indeterminate'] = (make_app(audio='indeterminate').snapshot(), op)
    a = make_app(); a.set_audio_status(AudioStatus('unavailable', 'auto_usb', 'cannot inspect ALSA devices (EIO)',
                                                   indeterminate=True))
    s['audio_indeterminate_playing'] = (playing(a), op)
    s['controller_missing'] = (make_app(controller='disconnected').snapshot(), op)
    a = make_app(); a.set_import_status(ImportStatus('copying', None, 400, 1000, '02_Song.flac', 'USB LABEL1'))
    s['import_in_progress'] = (a.snapshot(), op)
    a = make_app(); playing(a); a.set_import_status(ImportStatus('pending', 'validated; will activate automatically when '
                                                                  'playback is idle', pending_id='c' * 64))
    s['pending_setlist'] = (a.snapshot(), op)
    a = make_app()
    a.set_import_status(ImportStatus('failed', 'validation failed: 03_Outro.mp3: cannot be decoded; '
                                                'active setlist unchanged'))
    a.set_import_status(ImportStatus('removed'))     # the stick is pulled: the failure must stay visible
    a.set_import_status(ImportStatus('idle'))
    s['failed_import_retained'] = (a.snapshot(), op)
    s['startup'] = (CueApp(FakePlayer()).snapshot(), 'initialising')
    s['shutdown'] = (make_app().snapshot(), 'shutting_down')
    s['unicode_filenames'] = (make_app(names=('01_Café ☃.wav', '02_\U0001F3B5  tab\there\x1b[31m.wav',
                                              '03_日本語.flac')).snapshot(), op)
    s['restored_after_restart'] = (make_app().snapshot(), op)   # cached setlist, no import this session
    a = make_app()
    a.set_import_status(ImportStatus('failed', 'x'))
    a.set_import_status(ImportStatus('unchanged', 'identical setlist already active'))
    s['failed_import_cleared'] = (a.snapshot(), op)
    return s


def payload(snap, lifecycle, seq=42, mono=1000.0):
    return contract.build(snap, version='fixture', instance=INSTANCE, lifecycle=lifecycle, seq=seq, mono=mono,
                          interval=0.25)


def fixture_path(name):
    return os.path.join(FIXTURES, name + '.json')


def write_fixtures():
    os.makedirs(FIXTURES, exist_ok=True)
    for name, (snap, lifecycle) in scenarios().items():
        with open(fixture_path(name), 'w', encoding='utf-8') as f:
            json.dump(payload(snap, lifecycle), f, indent=2, ensure_ascii=True)
            f.write('\n')
