"""Plain-text operator terminal: a development/diagnostic controller.

It only translates lines into app commands and renders snapshots; it holds no
cue rules. Playback runs in adapter threads, so input stays responsive.
"""
import threading

from .app import CueApp, Snapshot
from .state import State

HELP = """Commands: GO  STOP  NEXT  PREVIOUS  RESET  STATUS  RELOAD  HELP  QUIT
  GO       start the armed cue            STOP   stop playback, re-arm the same cue
  NEXT     arm next cue (idle only)       PREVIOUS  arm previous cue (idle only)
  RESET    arm first cue (idle only)      STATUS show state
  RELOAD   rescan the source (idle only)  QUIT   stop playback and exit"""


def format_status(s: Snapshot) -> str:
    if s.position is None:
        text = f'[{s.state.value.upper()}] no cues'
    else:
        text = f'[{s.state.value.upper()}] cue {s.position}/{s.total} {s.filename}'
        if s.next_filename and s.state != State.COMPLETE:
            text += f' (next: {s.next_filename})'
        if s.duration:
            text += f' duration={s.duration:.1f}s'
        if s.progress is not None:
            text += f' progress~{int(s.progress * 100)}%'
        if s.session is not None:
            text += f' session={s.session}'
    if s.error:
        text += f'\n  ERROR: {s.error}'
    if s.source:
        text += f'\n  source: {s.source}'
    return text


class Terminal:
    def __init__(self, app: CueApp, reload=None, stdin=None, stdout=None):
        import sys
        self.app, self.reload = app, reload
        self.stdin, self.stdout = stdin or sys.stdin, stdout or sys.stdout
        self._out = threading.Lock()
        self._last: tuple | None = None

    def say(self, text: str) -> None:
        with self._out:
            print(text, file=self.stdout, flush=True)

    def on_change(self, s: Snapshot) -> None:
        key = (s.state, s.position, s.error)
        if key != self._last:
            self._last = key
            self.say(format_status(s).split('\n  source')[0])

    def run(self) -> None:
        self.app.subscribe(self.on_change)
        self.say('Cue terminal. Type HELP for commands.')
        self.say(format_status(self.app.snapshot()))
        for line in self.stdin:
            word = line.strip().lower()
            if not word:
                continue
            if word == 'quit':
                break
            if word == 'status':
                self.say(format_status(self.app.snapshot()))
            elif word == 'help':
                self.say(HELP)
            elif word == 'reload':
                self.say(self.reload() if self.reload else 'RELOAD unavailable')
            else:
                out = self.app.execute(word)
                if not out.accepted:
                    self.say(out.message)
