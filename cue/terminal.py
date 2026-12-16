"""Plain-text operator terminal: a development/diagnostic controller.

It only translates lines into app commands and renders snapshots; it holds no
cue rules. Playback runs in adapter threads, so input stays responsive.
"""
import threading
from dataclasses import replace

from .app import CueApp, Snapshot
from .state import State

HELP = """Commands: GO  STOP  NEXT  PREVIOUS  RESET  STATUS  RELOAD  ACTIVATE  HELP  QUIT
  GO       start the armed cue            STOP   stop playback, re-arm the same cue
  NEXT     arm next cue (idle only)       PREVIOUS  arm previous cue (idle only)
  RESET    arm first cue (idle only)      STATUS show state
  RELOAD   rescan the source              ACTIVATE  manual fallback: apply a deferred setlist (normally automatic)
           (never bypasses import)          QUIT   stop playback and exit"""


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
    text += _import_lines(s)
    if s.controller:
        text += f'\n  {controller_line(s.controller)}'
    if s.audio:
        text += f'\n  audio: {s.audio.state}: {s.audio.detail}'
    return text


def _mib(n) -> str:
    return f'{n / 1073741824:.1f} GiB' if n >= 1073741824 else f'{n / 1048576:.1f} MiB'


def import_line(i) -> str:
    text = f'import: {i.state}'
    if i.total and i.state in ('fingerprinting', 'copying', 'verifying'):
        text += f' {int(100 * i.done / i.total)}%'
    if i.current and i.state in ('fingerprinting', 'copying', 'verifying', 'validating'):
        text += f' ({i.current})'
    if i.detail:
        text += f': {i.detail}'
    return text


def controller_line(c) -> str:
    text = f'controller: {c.state}'
    if c.state != 'disabled' and c.identity:
        text += f' (configured {c.identity})'
    if c.device:
        text += f' device={c.device}'
    if c.detail:
        text += f': {c.detail}'
    if c.last_command:
        text += f'; last {c.last_command}' + ('' if c.last_accepted else ' (ignored)')
    return text


def _import_lines(s: Snapshot) -> str:
    out = []
    if s.import_status and s.import_status.state != 'idle':
        out.append(import_line(s.import_status))
    if s.import_status and s.import_status.pending_id:
        out.append(f'PENDING setlist {s.import_status.pending_id[:12]}: activates automatically when playback is idle')
    st = s.storage
    if st:
        free = _mib(st.free) if st.free is not None else 'unknown'
        out.append(f'setlist: {(s.setlist_id or "none")[:12]}  previous: {"yes" if st.previous_id else "no"}  '
                   f'cache: {_mib(st.usage)} of {_mib(st.max_total)}  free: {free}')
        out.extend(f'warning: {w}' for w in st.warnings)
    return ''.join(f'\n  {line}' for line in out)


class Terminal:
    def __init__(self, app: CueApp, reload=None, stdin=None, stdout=None, activate=None):
        import sys
        self.app, self.reload, self.activate = app, reload, activate
        self.stdin, self.stdout = stdin or sys.stdin, stdout or sys.stdout
        self._out = threading.Lock()
        self._last: tuple | None = None

    def say(self, text: str) -> None:
        with self._out:
            print(text, file=self.stdout, flush=True)

    def on_change(self, s: Snapshot) -> None:
        i = s.import_status
        c = s.controller
        key = (s.state, s.position, s.error, i and (i.state, i.detail), c and (c.state, c.detail))
        if key != self._last:
            prev, self._last = self._last, key
            if prev is None or prev[:3] != key[:3]:
                self.say(format_status(s).split('\n  source')[0].split('\n  import:')[0].split('\n  controller:')[0])
            if i and i.state != 'idle' and (prev is None or prev[3] != key[3]):
                self.say(f'  {import_line(i)}')
            if c and (prev is None or prev[4] != key[4]):
                self.say(f'  {controller_line(replace(c, last_command=None))}')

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
            elif word == 'activate':
                self.say(self.activate() if self.activate else 'ACTIVATE unavailable (no cache configured)')
            elif word == 'reload':
                self.say(self.reload() if self.reload else 'RELOAD unavailable')
            else:
                out = self.app.execute(word)
                if not out.accepted:
                    self.say(out.message)
