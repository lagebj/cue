"""SIMULATED cue state contract for prepared cues (ADR 0018, Accepted) beside the legacy rules.

This is a pure state-transition model driven by commands and playback EVENTS (started, ended, stopped,
released, error). Release execution is simulated by the `released` event: no audio, fade, scheduler or
player exists. It is NOT the deployed state machine and is not used by CueApp (tests/test_v1_isolation.py);
the deployed CueEngine stays the single operational authority. For legacy-kind cues it is observably identical
to CueEngine (exhaustive differential test in tests/test_prepared_cues.py), so the contract can be reviewed
and later folded into the one engine without changing USB-only behaviour.

Intents returned by command(): 'play', 'stop' (cancel, then re-arm the same cue on `stopped`), 'release'
(authored release, normal termination, then arm next on `released`) and 'abort' (hard abort of in-appliance
audio). An 'abort' intent is a REQUEST, not evidence: the state stays STOPPING on the same instance until the
`aborted` acknowledgement for that instance arrives, and only then is the interrupted cue re-armed. Until
then GO, navigation and further STOPs are refused, and a late `released`, `stopped` or `ended` cannot advance
or re-arm anything. A failed abort is ERROR with silence unconfirmed: nothing may re-arm, start or be loaded (sequence
replacement is refused too) until a late `aborted` confirms termination, after which the operator acknowledges
the error as usual and ordinary loading resumes.
"""
from dataclasses import dataclass

from cue.state import ACTIVE, State

from .model import Build, Termination


@dataclass(frozen=True)
class SimCue:
    """`stop_completion` is the explicit authored normal-STOP completion policy of spec 6.2 (None = the default of the cue kind:
    a finite cue re-arms on early STOP, an operator-ended cue arms the next after its release). 'rearm_same' and 'arm_next' override
    the default for a prepared cue; a legacy cue never carries one. A hard abort always re-arms the interrupted cue."""
    cue_id: str
    termination: Termination
    stop_completion: str | None = None


class PreparedCueEngine:
    def __init__(self, cues: tuple[SimCue, ...] = ()):
        self.cues: tuple[SimCue, ...] = ()
        self.index = 0
        self.state = State.EMPTY
        self.generation = 0
        self.error: str | None = None
        self._release = False
        self._abort = False          # hard abort requested, termination not yet acknowledged
        self._unconfirmed = False    # ERROR raised by a failed abort: silence is not confirmed
        if cues:
            self.load(tuple(cues))

    @property
    def active(self) -> bool:
        return self.state in ACTIVE

    @property
    def termination_unconfirmed(self) -> bool:
        """True while a requested hard abort has not been acknowledged, including after it failed. This is
        independent of the visible state: ERROR does not by itself mean the appliance is silent."""
        return self._unconfirmed or (self.state == State.STOPPING and self._abort)

    @property
    def safe_to_replace(self) -> bool:
        return not self.active and not self.termination_unconfirmed

    @property
    def session(self) -> int | None:
        """The playback instance that is, or may still be, sounding: active, or owing an abort acknowledgement."""
        return self.generation if self.active or self.termination_unconfirmed else None

    def load(self, cues: tuple[SimCue, ...]) -> bool:
        """Replace the sequence. Refused, changing nothing, while playback is active or termination is
        unconfirmed: replacement would discard the instance identity that the acknowledgement needs."""
        if not self.safe_to_replace or not cues:
            return False
        self.cues, self.index, self.state, self.error = tuple(cues), 0, State.READY, None
        self._release = self._abort = self._unconfirmed = False
        self.generation += 1
        return True

    def _policy(self) -> str | None:
        return self.cues[self.index].stop_completion if self.cues else None

    def _kind(self) -> Termination | None:
        return self.cues[self.index].termination if self.cues else None

    def _arm(self, index: int) -> None:
        self.index, self.state, self.error = index, State.READY, None
        self._release = self._abort = self._unconfirmed = False

    def command(self, command: str) -> str | None:
        s = self.state
        if s == State.ERROR and self._unconfirmed:
            return None                         # silence is not confirmed: nothing may re-arm or start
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
            if s == State.STOPPING and kind != Termination.LEGACY and not self._abort:
                self._abort = True            # request only: the same instance must acknowledge termination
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

    def event(self, event: str, generation: int, detail: str | None = None, unconfirmed: bool = False) -> bool:
        """`unconfirmed` is evidence from the executor that silence could not be established when it reported the error (any path, not
        only a failed abort). It makes the error carry the same protection as a failed abort: only a late `aborted` acknowledgement for
        this instance confirms silence. Without it the behaviour is exactly the earlier contract."""
        if generation != self.generation:
            return False
        if event == 'error' and self.active:
            self.state, self.error = State.ERROR, detail or 'playback error'
            self._unconfirmed, self._abort, self._release = self._abort or bool(unconfirmed), False, False
        elif event == 'aborted' and self.state == State.STOPPING and self._abort:
            self._arm(self.index)
        elif event == 'aborted' and self.state == State.ERROR and self._unconfirmed:
            self._unconfirmed = False           # termination confirmed late; the error still needs acknowledging
        elif event == 'started' and self.state == State.STARTING:
            self.state = State.PLAYING
        elif event == 'stopped' and self.state == State.STOPPING and not self._release and not self._abort:
            self._advance() if self._policy() == 'arm_next' else self._arm(self.index)
        elif event == 'released' and self.state == State.STOPPING and self._release and not self._abort:
            self._arm(self.index) if self._policy() == 'rearm_same' else self._advance()
        elif event == 'ended' and self.state == State.PLAYING and self._kind() != Termination.OPERATOR_ENDED:
            self._advance()
        else:
            return False
        return True


def sequence_from_build(build: Build) -> tuple[SimCue, ...]:
    """The cue sequence a build would arm: songs in setlist order, cues in explicit order."""
    return tuple(SimCue(c.cue_id, c.termination) for e in build.entries for c in e.revision.cues)
