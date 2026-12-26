"""Entry point: python3 -m cue --config PATH"""
import argparse
import logging
import os
import signal
import sys
import threading

from . import logs
from .app import CueApp
from .audio import AudioMonitor, AudioResolver
from .cache import CacheError, CacheStore
from .config import ConfigError, load
from .hid import Controller
from .importer import Importer
from .ingest import Ingest
from .loader import load_candidate
from .loudness import Analyser
from .planner import GainPlanner
from .playback import MpvPlayer
from .publisher import StatusPublisher, preflight
from .status import ControllerStatus
from .terminal import Terminal
from .usb import DirectoryProvider, LsblkProvider
from .validate import Validator


def _version() -> str:
    try:
        with open(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'VERSION')) as f:
            return f.read().strip() or 'unknown'
    except OSError:
        return 'development'


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog='cue', description='Cue audio cue player (terminal controller)')
    ap.add_argument('--config', required=True, help='path to YAML configuration')
    ap.add_argument('--headless', action='store_true',
                    help='appliance mode: no terminal, stdin or TTY; runs until SIGTERM/SIGINT')
    ap.add_argument('--diagnose', action='store_true',
                    help='print a read-only summary of version, audio, controller and cache, then exit')
    args = ap.parse_args(argv)
    try:
        cfg = load(args.config)
    except ConfigError as e:
        print('Invalid configuration:', *e.problems, sep='\n  - ', file=sys.stderr)
        return 2
    if args.diagnose:
        from .diagnose import report
        report(cfg, _version())
        return 0
    logs.setup(cfg.log_level, cfg.log_format)
    logs.event(logging.INFO, 'startup', version=_version(), headless=args.headless, config=args.config,
               backend=cfg.audio.backend, selection=cfg.audio.selection, device=cfg.audio.device,
               source=cfg.source_directory)
    app = CueApp()
    app.configure_normalization(cfg.normalization)
    resolver = AudioResolver(cfg.audio)
    player = MpvPlayer(cfg.audio, app.on_playback_event, cfg.start_timeout, cfg.stop_timeout, resolver=resolver)
    app.attach_player(player)
    app.audio_gate = resolver.gate
    audio = AudioMonitor(app, resolver, player)
    validator = Validator()
    term = Terminal(app)
    publisher = None
    if cfg.status.file:   # every check of the destination runs on the publisher's worker, never here
        publisher = StatusPublisher(app, cfg.status.file, _version(), cfg.status.interval,
                                    preflight=lambda: preflight(cfg.status.file, cfg.status.allow_non_volatile))
    else:
        logs.event(logging.INFO, 'status_publication_off')
    ingest = None
    startup_notes: list[str] = []

    if cfg.source_mode == 'directory':
        def reload() -> str:  # M1 development path: play directly from the directory, no cache
            res = load_candidate(cfg, validator)
            if res.empty:
                return 'Source is empty; active setlist unchanged.' if app.snapshot().total else 'EMPTY: no audio files in source.'
            if res.discovery is None:
                return 'Setlist INVALID, not activated:\n  ' + '\n  '.join(res.problems)
            if not app.load_setlist(res.discovery):
                return 'Reload refused (playback active); active setlist unchanged.'
            return 'Setlist loaded.' + ''.join(f'\n  warning: {w}' for w in res.warnings)
        startup = reload
    else:
        store = CacheStore(cfg.cache.directory, cfg.cache, cfg.supported_formats)
        try:
            report = store.open()
        except CacheError as e:
            print(f'Cache unavailable: {e}', file=sys.stderr)
            return 3
        startup_notes = report.actions + report.warnings
        planner = None
        if cfg.normalization.enabled:      # opt-in (ADR 0022): without it nothing is measured and gain stays unity
            planner = GainPlanner(cfg.normalization, Analyser(), lambda: store.measurements,
                                  app.set_normalization_activity)
        importer = Importer(store, validator, cfg.supported_formats, planner=planner)
        provider = (DirectoryProvider(cfg.source_directory) if cfg.source_mode == 'simulated_usb'
                    else LsblkProvider(cfg.usb.filesystems, cfg.cache.directory, cfg.usb.mount_timeout))
        ingest = Ingest(app, store, importer, provider, cfg.usb.poll_interval, cfg.usb.import_timeout, startup_notes,
                         planner)

        def startup() -> str:
            # Restore the last COMMITTED setlist from local storage; never plays, never needs the USB device.
            msg = 'EMPTY: no cached setlist; insert a USB setlist.'
            gid = store.state.active
            if gid:
                try:
                    d = store.load_discovery(gid)
                    app.load_setlist(d, gid)
                    msg = f'Cached setlist {gid[:12]} loaded ({len(d.cues)} cues).'
                except CacheError as e:
                    msg = f'Cached setlist unusable: {e}'
            ingest.refresh_storage()
            return msg + ''.join(f'\n  recovery: {n}' for n in startup_notes)

        def reload() -> str:
            ingest.rescan()
            return 'Rescanning removable media. An unchanged setlist is not re-imported.'
        term.activate = ingest.activate_pending
    term.reload = reload

    controller = None
    if cfg.controller is not None:
        if cfg.controller.enabled:
            controller = Controller(app, cfg.controller)
        else:
            app.set_controller_status(ControllerStatus('disabled'))

    stop = threading.Event()

    def on_term(signum, frame):
        if args.headless:
            stop.set()
        else:
            raise SystemExit(0)
    signal.signal(signal.SIGTERM, on_term)
    if args.headless:
        signal.signal(signal.SIGINT, on_term)
    code = 0
    try:
        if publisher:
            publisher.start()   # initial snapshot (lifecycle initialising) before anything else is started
        msg = startup()
        if args.headless:
            logs.event(logging.INFO, 'startup_state', detail=msg)
        else:
            term.say(msg)
        audio.start()
        if ingest:
            ingest.start()
        if controller:
            controller.start()  # discovery runs in its own thread; a missing controller never blocks startup
        if publisher:
            publisher.set_lifecycle('operational')
        if args.headless:
            # never touches stdin: EOF/closed stdin/no TTY cannot end the process; only a signal does
            while not stop.wait(3600):
                pass
            logs.event(logging.INFO, 'shutdown_signal')
        else:
            term.run()
    except (KeyboardInterrupt, SystemExit):
        pass
    finally:
        if publisher:
            publisher.set_lifecycle('shutting_down')   # from here on the status can never indicate readiness
        audio.stop()
        if controller:
            controller.stop()
        if ingest:
            ingest.stop()
            ingest.store.close()
        app.shutdown()
        if publisher:
            publisher.stop(1.0)   # bounded; a stalled status write must never hold up shutdown
        logs.event(logging.INFO, 'shutdown_complete')
    return code


if __name__ == '__main__':
    sys.exit(main())
