"""SIMULATED cue state contract for prepared cues (ADR 0018, Accepted) beside the legacy rules.

This is a pure state-transition model driven by commands and playback EVENTS (started, ended, stopped,
released, error). Release execution is simulated by the `released` event: no audio, fade, scheduler or
player exists. It is NOT the deployed state machine and is not used by CueApp (tests/test_v1_isolation.py);
the deployed CueEngine stays the single operational authority. For legacy-kind cues it is observably identical
to CueEngine (exhaustive differential test in tests/test_prepared_cues.py), so the contract can be reviewed
and later folded into the one engine without changing USB-only behaviour.

Intents returned by command(): 'play', 'stop' (cancel, then re-arm the same cue on `stopped`), 'release'
(authored release, normal termination, then arm next on `released`) and 'abort' (stop in-appliance audio at
once; the interrupted cue is re-armed immediately and its instance invalidated).
"""
from dataclasses import dataclass

from cue.state import ACTIVE, State

from .model import Build, Termination


@dataclass(frozen=True)
class SimCue:
    cue_id: str
    termination: Termination


class PreparedCueEngine:
    def __init__(self, cues: tuple[SimCue, ...] = ()):
        self.cues: tuple[SimCue, ...] = ()
        self.index = 0
        self.state = State.EMPTY
        self.generation = 0
        self.error: str | None = None
        self._release = False
        if cues:
            self.load(tuple(cues))

    @property
    def active(self) -> bool:
        return self.state in ACTIVE

    @property
    def session(self) -> int | None:
        return self.generation if self.active else None

    def load(self, cues: tuple[SimCue, ...]) -> bool:
        if self.active or not cues:
            return False
        self.cues, self.index, self.state, self.error, self._release = tuple(cues), 0, State.READY, None, False
        self.generation += 1
        return True

    def _kind(self) -> Termination | None:
        return self.cues[self.index].termination if self.cues else None

    def _arm(self, index: int) -> None:
        self.index, self.state, self.error, self._release = index, State.READY, None, False

    def command(self, command: str) -> str | None:
        s = self.state
        if command == 'go' and s == State.READY:
            self.generation += 1
            self.state = State.STARTING
            return 'play'
        if command == 'stop':
            kind = self._kind()
            if s == State.STARTING:
                self.state = State.STOPPING
                return 'stop'
            if s == State.PLAYING:
                self.state = State.STOPPING
                if kind == Termination.OPERATOR_ENDED:
                    self._release = True
                    return 'release'
                return 'stop'
            if s == State.STOPPING and kind != Termination.LEGACY:
                self.generation += 1          # the aborted instance can no longer report anything
                self._arm(self.index)
                return 'abort'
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
            self._arm(len(self.cues) - 1)
        return None

    def _advance(self) -> None:
        if self.index + 1 == len(self.cues):
            self.state = State.COMPLETE
        else:
            self._arm(self.index + 1)
        self._release = False

    def event(self, event: str, generation: int, detail: str | None = None) -> bool:
        if generation != self.generation:
            return False
        if event == 'error' and self.active:
            self.state, self.error, self._release = State.ERROR, detail or 'playback error', False
        elif event == 'started' and self.state == State.STARTING:
            self.state = State.PLAYING
        elif event == 'stopped' and self.state == State.STOPPING and not self._release:
            self._arm(self.index)
        elif event == 'released' and self.state == State.STOPPING and self._release:
            self._advance()
        elif event == 'ended' and self.state == State.PLAYING and self._kind() != Termination.OPERATOR_ENDED:
            self._advance()
        else:
            return False
        return True


def sequence_from_build(build: Build) -> tuple[SimCue, ...]:
    """The cue sequence a build would arm: songs in setlist order, cues in explicit order."""
    return tuple(SimCue(c.cue_id, c.termination) for e in build.entries for c in e.revision.cues)
