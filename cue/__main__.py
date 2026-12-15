"""Entry point: python3 -m cue --config PATH"""
import argparse
import logging
import signal
import sys

from . import logs
from .app import CueApp
from .config import ConfigError, load
from .loader import load_candidate
from .playback import MpvPlayer
from .terminal import Terminal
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

    def reload() -> str:
        res = load_candidate(cfg, validator)
        if res.empty:
            return 'Source is empty; active setlist unchanged.' if app.snapshot().total else 'EMPTY: no audio files in source.'
        if res.discovery is None:
            return 'Setlist INVALID, not activated:\n  ' + '\n  '.join(res.problems)
        if not app.load_setlist(res.discovery):
            return 'Reload refused (playback active); active setlist unchanged.'
        return 'Setlist loaded.' + ''.join(f'\n  warning: {w}' for w in res.warnings)
    term.reload = reload

    def on_term(signum, frame):
        raise SystemExit(0)
    signal.signal(signal.SIGTERM, on_term)
    code = 0
    try:
        term.say(reload())
        term.run()
    except (KeyboardInterrupt, SystemExit):
        pass
    finally:
        app.shutdown()
        logs.event(logging.INFO, 'shutdown_complete')
    return code


if __name__ == '__main__':
    sys.exit(main())
