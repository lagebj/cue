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

from .clock import TimingMode


class Invalidation(str, Enum):
    REPETITION = 'repetition'
    RESET = 'reset'
    NAVIGATION = 'navigation'
    SONG_SELECTED = 'song_selected'
    MODE_TRANSITION = 'mode_transition'
    RUN_END = 'run_end'
    RESTART = 'restart'


class TimingContexts:
    def __init__(self, clock, mode):
        self.clock = clock
        self.mode = mode                 # the mode this tracking context belongs to; evidence is never carried across a mode transition
        self.song_id = None
        self.armed = False               # the selected song is explicitly armed as timing-sensitive
        self.cue_id = None               # the cue of the CURRENT or most recent execution
        self.armed_cue = None            # the cue explicitly armed for timing observation (arm_cue), with its authored passage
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
        self.song_id, self.armed, self.cue_id, self.armed_cue, self.passage_key, self.generation = song_id, bool(armed), None, None, None, None

    def arm_cue(self, cue_id: str, passage_key: str) -> None:
        self.armed_cue, self.passage_key = cue_id, passage_key

    def set_mode(self, mode) -> None:
        """A mode transition ends the tracking context: nothing observed or installed in one mode (a rehearsal candidate in particular)
        is visible in another."""
        if mode != self.mode:
            self.invalidate(Invalidation.MODE_TRANSITION)
            self.clock.release_execution()
            self.mode = mode

    def would_repeat(self, cue_id: str) -> bool:
        """True when starting `cue_id` now is a REPETITION: asked by admission BEFORE anything is committed (a pure question)."""
        return cue_id in self.executed

    def binding_refusal(self, *, song_id, passage_key, cue_id, mode, rate, relationship, policy) -> str | None:
        """Why this context may NOT serve an execution of `cue_id` of `song_id`/`passage_key` in `mode` at `rate` under `relationship`, or None.
        Pure: it reads and changes nothing, so a refused GO leaves the caller-owned context exactly as it was."""
        if self.song_id != song_id or not self.armed:
            return 'CONTEXT_SONG_MISMATCH'
        if self.armed_cue is not None and self.armed_cue != cue_id:
            return 'CONTEXT_CUE_MISMATCH'
        if self.armed_cue is not None and self.passage_key != passage_key:
            return 'CONTEXT_PASSAGE_MISMATCH'
        if self.generation is not None:
            return 'CONTEXT_EXECUTION_ACTIVE'              # another generation still owns this tracking context
        if self.mode != mode:
            return 'CONTEXT_MODE_MISMATCH'
        c = self.clock
        if c.rate != rate:
            return 'CONTEXT_RATE_MISMATCH'
        if c.rel != relationship:
            return 'CONTEXT_RELATIONSHIP_MISMATCH'
        if c.policy != policy:
            return 'CLOCK_POLICY_MISMATCH'
        if c.prior is not None and c.prior.source == 'candidate' and mode is not TimingMode.REHEARSAL:
            return 'CONTEXT_CANDIDATE_LEAK'
        return None

    def begin_execution(self, cue_id: str, generation: int) -> None:
        """A cue starts. Starting the same cue again within one scope is a REPETITION: the earlier tracking context is not carried over."""
        if cue_id in self.executed:
            self.invalidate(Invalidation.REPETITION)
        self.executed.add(cue_id)
        self.cue_id, self.generation = cue_id, generation

    def end_execution(self, generation: int | None = None) -> bool:
        """The execution of `generation` has positively ended. A stale or duplicate callback of an OLDER generation changes nothing while a
        newer generation owns the context. Without a generation (direct use) the current owner ends."""
        if generation is not None and self.generation is not None and self.generation != generation:
            return False
        self.generation = None
        self.clock.release_execution()                     # a prior or anchor installed for the run never outlives it
        return True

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
