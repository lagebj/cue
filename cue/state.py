"""Pure state model; adapters must serialize events and execute returned intent.

The engine is the single authoritative cue state machine. It performs no I/O.
Callers must serialize all calls (CueApp holds one lock around it).
"""
from dataclasses import dataclass
from enum import Enum


class State(str, Enum):
    EMPTY = 'empty'
    READY = 'ready'
    STARTING = 'starting'
    PLAYING = 'playing'
    STOPPING = 'stopping'
    COMPLETE = 'complete'
    ERROR = 'error'


ACTIVE = (State.STARTING, State.PLAYING, State.STOPPING)


@dataclass
class CueEngine:
    cues: tuple[str, ...] = ()
    index: int = 0
    state: State = State.EMPTY
    generation: int = 0
    error: str | None = None

    @property
    def active(self) -> bool:
        return self.state in ACTIVE

    @property
    def session(self) -> int | None:
        """Playback session id (generation) while playback is active."""
        return self.generation if self.active else None

    def load(self, cues: tuple[str, ...]) -> bool:
        if self.active or not cues:
            return False
        self.cues = cues
        self.index = 0
        self.generation += 1
        self.state = State.READY
        self.error = None
        return True

    def command(self, command: str) -> str | None:
        """Apply an operator command; return an intent ('play'/'stop') or None.

        Ignored commands leave the engine unchanged. Behaviour in the
        non-playing states beyond READY (docs/REQUIREMENTS.md):
          ERROR:    STOP acknowledges and re-arms the same cue; NEXT/PREVIOUS/RESET
                    navigate and clear the error; GO is ignored (no implicit retry).
          COMPLETE: RESET arms the first cue, PREVIOUS arms the final cue; GO/NEXT/STOP are ignored.
        Navigation (NEXT/PREVIOUS/RESET) never plays, never wraps and is ignored while STARTING/PLAYING/STOPPING.
          EMPTY:    everything ignored.
        """
        s = self.state
        if command == 'go' and s == State.READY:
            self.generation += 1
            self.state = State.STARTING
            return 'play'
        if command == 'stop':
            if s in (State.STARTING, State.PLAYING):
                self.state = State.STOPPING
                return 'stop'
            if s == State.ERROR and self.cues:
                self._arm(self.index)
            return None
        if command == 'reset' and s in (State.READY, State.COMPLETE, State.ERROR) and self.cues:
            self._arm(0)
        elif command == 'next' and s in (State.READY, State.ERROR):
            self._arm(min(self.index + 1, len(self.cues) - 1))
        elif command == 'previous' and s in (State.READY, State.ERROR):
            self._arm(max(0, self.index - 1))
        elif command == 'previous' and s == State.COMPLETE and self.cues:
            self._arm(len(self.cues) - 1)   # back to the final cue (the set completed after it)
        return None

    def _arm(self, index: int) -> None:
        self.index = index
        self.state = State.READY
        self.error = None

    def event(self, event: str, generation: int, detail: str | None = None) -> bool:
        """Apply a playback lifecycle event; return True if it changed state.

        Events carrying a non-current generation, or invalid for the current
        state (duplicates), are ignored.
        """
        if generation != self.generation:
            return False
        if event == 'error' and self.active:
            self.state = State.ERROR
            self.error = detail or 'playback error'
        elif event == 'started' and self.state == State.STARTING:
            self.state = State.PLAYING
        elif event == 'stopped' and self.state == State.STOPPING:
            self.state = State.READY
        elif event == 'ended' and self.state == State.PLAYING:
            if self.index + 1 == len(self.cues):
                self.state = State.COMPLETE
            else:
                self.index += 1
                self.state = State.READY
        else:
            return False
        return True
