"""Application boundary: the one place where operator commands and playback
events are serialized onto the authoritative CueEngine.

Controllers (terminal now, USB HID later) call execute()/snapshot(); the
playback adapter reports through on_playback_event(). Neither contains cue rules.
"""
import logging
import threading
import time
from dataclasses import dataclass

from . import logs
from .setlist import Cue, Discovery
from .state import CueEngine, State

COMMANDS = ('go', 'stop', 'next', 'previous', 'reset')


@dataclass(frozen=True)
class Snapshot:
    state: State
    session: int | None
    position: int | None  # 1-based armed cue
    total: int
    filename: str | None
    next_filename: str | None
    duration: float | None
    progress: float | None  # wall-clock estimate since playback start, 0..1
    error: str | None
    source: str | None
    warnings: tuple[str, ...] = ()


@dataclass(frozen=True)
class Outcome:
    accepted: bool
    message: str


class CueApp:
    def __init__(self, player=None):
        self.engine = CueEngine()
        self.player = player  # needs play(session, path), stop(session)
        self._lock = threading.RLock()
        self._cues: tuple[Cue, ...] = ()
        self._source: str | None = None
        self._warnings: tuple[str, ...] = ()
        self._listeners: list = []
        self._started_at: float | None = None
        self._shutdown = False

    def subscribe(self, listener) -> None:
        """listener(snapshot) is called after every state change, under the app lock; keep it quick."""
        self._listeners.append(listener)

    def attach_player(self, player) -> None:
        self.player = player

    # -- queries ---------------------------------------------------------------
    def snapshot(self) -> Snapshot:
        with self._lock:
            e = self.engine
            has = bool(e.cues) and e.state != State.EMPTY
            cue = self._cues[e.index] if has else None
            nxt = self._cues[e.index + 1] if has and e.index + 1 < len(self._cues) else None
            progress = None
            if e.state == State.PLAYING and self._started_at and cue and cue.duration:
                progress = min(1.0, (time.monotonic() - self._started_at) / cue.duration)
            return Snapshot(e.state, e.session, e.index + 1 if has else None, len(self._cues),
                            cue.filename if cue else None, nxt.filename if nxt else None,
                            cue.duration if cue else None, progress, e.error, self._source, self._warnings)

    # -- setlist ---------------------------------------------------------------
    def load_setlist(self, d: Discovery) -> bool:
        """Activate a validated setlist. Refused (previous one retained) during playback or if empty."""
        with self._lock:
            if self._shutdown or not self.engine.load(tuple(c.filename for c in d.cues)):
                logs.event(logging.WARNING, 'setlist_rejected', source=d.source, cues=len(d.cues),
                           state=self.engine.state.value)
                return False
            self._cues, self._source, self._warnings = d.cues, d.source, d.warnings
            logs.event(logging.INFO, 'setlist_activated', source=d.source, cues=len(d.cues))
            self._changed()
            return True

    # -- commands ----------------------------------------------------------------
    def execute(self, command: str) -> Outcome:
        command = command.lower()
        if command not in COMMANDS:
            return Outcome(False, f'unknown command: {command}')
        with self._lock:
            e = self.engine
            before = (e.state, e.index)
            if self._shutdown:
                intent = None
            else:
                intent = e.command(command)
            if intent == 'play':
                cue = self._cues[e.index]
                logs.event(logging.INFO, 'command', command=command, state=e.state.value, session=e.generation)
                self._changed()
                try:
                    self.player.play(e.generation, cue.path)
                except Exception as ex:
                    self._event('error', e.generation, f'cannot start playback: {ex}')
                return Outcome(True, f'starting {cue.filename}')
            if intent == 'stop':
                logs.event(logging.INFO, 'command', command=command, state=e.state.value, session=e.generation)
                self.player.stop(e.generation)
                self._changed()
                return Outcome(True, 'stopping')
            if (e.state, e.index) == before:
                logs.event(logging.INFO, 'command_ignored', command=command, state=e.state.value)
                return Outcome(False, f'{command.upper()} ignored in state {e.state.value.upper()}')
            logs.event(logging.INFO, 'command', command=command, state=e.state.value, index=e.index)
            self._changed()
            return Outcome(True, command.upper())

    # -- playback events (called from adapter threads) -------------------------------
    def on_playback_event(self, event: str, session: int, detail: str | None = None) -> None:
        with self._lock:
            self._event(event, session, detail)

    def _event(self, event: str, session: int, detail: str | None) -> None:
        before = self.engine.state
        applied = self.engine.event(event, session, detail)
        if not applied:
            logs.event(logging.INFO, 'playback_event_ignored', event=event, session=session,
                       current_session=self.engine.generation, state=before.value)
            return
        if event == 'started':
            self._started_at = time.monotonic()
        logs.event(logging.ERROR if event == 'error' else logging.INFO, 'state_transition',
                   event=event, session=session, source_state=before.value,
                   state=self.engine.state.value, index=self.engine.index, detail=detail)
        self._changed()

    def _changed(self) -> None:
        snap = self.snapshot()
        for fn in list(self._listeners):
            try:
                fn(snap)
            except Exception:
                logging.getLogger('cue').exception('listener failed')

    # -- lifecycle -----------------------------------------------------------------
    def shutdown(self) -> None:
        """Stop playback and release player resources. Idempotent; must not hold the app lock while joining."""
        with self._lock:
            if self._shutdown:
                return
            self._shutdown = True
            player = self.player
        logs.event(logging.INFO, 'shutdown_requested', state=self.engine.state.value)
        if player is not None:
            player.close()
