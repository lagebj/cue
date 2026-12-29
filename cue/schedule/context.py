"""Volatile song, cue and passage timing contexts (V5T; spec 7.5, A114, ADR 0039).

Five things are kept distinct and none implies another: the SELECTED song, the ACTIVE cue, the authored PASSAGE, the current
EXECUTION generation and the timing EVIDENCE SCOPE. Everything here is volatile: restart forgets it, nothing is written anywhere, no
timing knowledge is read or modified.

Rules:
  * Timing observation between cues happens only while an explicitly armed, timing-sensitive song is selected and no cue is active.
    Observation is evidence gathering only: silence is not cue completion and never generates, triggers, advances or navigates.
  * Any of REPETITION, RESET, NAVIGATION, SONG_SELECTED, MODE_TRANSITION, RUN_END, RESTART invalidates the tracking context: the clock
    drops its volatile state and moves to a new evidence scope, so evidence of the old scope is refused (fenced) from then on.
  * A timing state change never changes the mode, the armed cue, the control epoch or the setlist position: this class has no way to.
"""
from enum import Enum


class Invalidation(str, Enum):
    REPETITION = 'repetition'
    RESET = 'reset'
    NAVIGATION = 'navigation'
    SONG_SELECTED = 'song_selected'
    MODE_TRANSITION = 'mode_transition'
    RUN_END = 'run_end'
    RESTART = 'restart'


class TimingContexts:
    def __init__(self, clock):
        self.clock = clock
        self.song_id = None
        self.armed = False               # the selected song is explicitly armed as timing-sensitive
        self.cue_id = None
        self.passage_key = None
        self.generation = None           # of the CURRENT execution; None between cues
        self.executed: set = set()       # cues executed within the current evidence scope (repetition detection), bounded by the setlist
        self.invalidations = 0
        self.last_reason = None

    @property
    def scope(self) -> int:
        return self.clock.scope

    def select_song(self, song_id: str, armed: bool) -> None:
        """Selecting a (possibly the same) song always starts a new evidence scope."""
        self.invalidate(Invalidation.SONG_SELECTED)
        self.song_id, self.armed, self.cue_id, self.passage_key, self.generation = song_id, bool(armed), None, None, None

    def arm_cue(self, cue_id: str, passage_key: str) -> None:
        self.cue_id, self.passage_key = cue_id, passage_key

    def begin_execution(self, cue_id: str, generation: int) -> None:
        """A cue starts. Starting the same cue again within one scope is a REPETITION: the earlier tracking context is not carried over."""
        if cue_id in self.executed:
            self.invalidate(Invalidation.REPETITION)
        self.executed.add(cue_id)
        self.cue_id, self.generation = cue_id, generation

    def end_execution(self) -> None:
        self.generation = None

    def invalidate(self, reason: Invalidation) -> int:
        self.invalidations += 1
        self.last_reason = reason
        self.executed = set()
        self.generation = None if reason is not Invalidation.REPETITION else self.generation
        return self.clock.invalidate()

    def gap_observation_allowed(self) -> bool:
        return self.armed and self.song_id is not None and self.generation is None

    def observe(self, obs, scope: int, now_frame: int, mono_ms: int) -> str:
        """Evidence gathered between cues, or during one. Between cues it is accepted only for an explicitly armed song."""
        if self.generation is None and not self.gap_observation_allowed():
            return 'GAP_OBSERVATION_NOT_ARMED'
        return self.clock.observe(obs, scope, now_frame, mono_ms)
