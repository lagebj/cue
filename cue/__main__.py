"""Entry point: python3 -m cue --config PATH"""
import argparse
import logging
import signal
import sys

from . import logs
from .app import CueApp
from .cache import CacheError, CacheStore
from .config import ConfigError, load
from .hid import Controller
from .importer import Importer
from .ingest import Ingest
from .loader import load_candidate
from .playback import MpvPlayer
from .status import ControllerStatus
from .terminal import Terminal
from .usb import DirectoryProvider, LsblkProvider
from .validate import Validator


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog='cue', description='Cue audio cue player (terminal controller)')
    ap.add_argument('--config', required=True, help='path to YAML configuration')
    args = ap.parse_args(argv)
    try:
        cfg = load(args.config)
    except ConfigError as e:
        print('Invalid configuration:', *e.problems, sep='\n  - ', file=sys.stderr)
        return 2
    logs.setup(cfg.log_level, cfg.log_format)
    logs.event(logging.INFO, 'startup', config=args.config, backend=cfg.audio.backend,
               device=cfg.audio.device, source=cfg.source_directory)
    app = CueApp()
    app.attach_player(MpvPlayer(cfg.audio, app.on_playback_event, cfg.start_timeout, cfg.stop_timeout))
    validator = Validator()
    term = Terminal(app)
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
        importer = Importer(store, validator, cfg.supported_formats)
        provider = (DirectoryProvider(cfg.source_directory) if cfg.source_mode == 'simulated_usb'
                    else LsblkProvider(cfg.usb.filesystems, cfg.cache.directory, cfg.usb.mount_timeout))
        ingest = Ingest(app, store, importer, provider, cfg.usb.poll_interval, cfg.usb.import_timeout, startup_notes)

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

    def on_term(signum, frame):
        raise SystemExit(0)
    signal.signal(signal.SIGTERM, on_term)
    code = 0
    try:
        term.say(startup())
        if ingest:
            ingest.start()
        if controller:
            controller.start()  # discovery runs in its own thread; a missing controller never blocks startup
        term.run()
    except (KeyboardInterrupt, SystemExit):
        pass
    finally:
        if controller:
            controller.stop()
        if ingest:
            ingest.stop()
            ingest.store.close()
        app.shutdown()
        logs.event(logging.INFO, 'shutdown_complete')
    return code


if __name__ == '__main__':
    sys.exit(main())
