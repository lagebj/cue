"""Operating-mode mechanism of ADR 0016: explicit mode identity, central command admission, a control epoch
that invalidates stale commands, idle-only transitions and quiescence preconditions.

Pure and deterministic: no I/O, threads or playback. `CueApp` owns exactly one ModeState and serialises every
call under its own lock, so it stays the only operational authority. Only PERFORMANCE is enabled in the
deployed appliance; CREATIVE and MANAGEMENT exist as values so the mechanism is testable and extensible, and
are enabled only by explicit construction in tests until the milestones that need them (ADR 0016 owner decision).
"""
from dataclasses import dataclass
from enum import Enum


class Mode(str, Enum):
    PERFORMANCE = 'performance'
    CREATIVE = 'creative'
    MANAGEMENT = 'management'


# Semantic commands admitted in PERFORMANCE: the shipped vocabulary (physical HID mappings are unchanged).
PERFORMANCE_COMMANDS = ('go', 'stop', 'next', 'previous', 'reset')
ADMITTED_COMMANDS = {
    Mode.PERFORMANCE: frozenset(PERFORMANCE_COMMANDS),
    # Creative and management operations are admitted by later milestones (V2/V7, spec 10.4); performance
    # commands are never admitted there, so a pedal GO cannot start a performance cue outside PERFORMANCE.
    Mode.CREATIVE: frozenset(),
    Mode.MANAGEMENT: frozenset(),
}


@dataclass(frozen=True)
class Decision:
    accepted: bool
    reason: str | None = None


class ModeState:
    """The mode and control epoch. Every start is PERFORMANCE at epoch 0, silent: there is deliberately no way
    to construct another start, so boot, recovery and reconnection cannot land in, or resume, another mode."""

    def __init__(self, enabled: tuple[Mode, ...] = (Mode.PERFORMANCE,)):
        enabled = tuple(enabled)
        if Mode.PERFORMANCE not in enabled:
            raise ValueError('PERFORMANCE must always be enabled')
        self.enabled = enabled
        self._mode = Mode.PERFORMANCE
        self._epoch = 0

    @property
    def mode(self) -> Mode:
        return self._mode

    @property
    def epoch(self) -> int:
        return self._epoch

    def request(self, target: Mode, *, audio_active: bool | None, quiesce_creative=None) -> Decision:
        """Explicit mode change. Refused, changing nothing, unless the appliance is provably idle and, when
        entering PERFORMANCE, creative work has been cancelled and joined (`quiesce_creative()` returns True).
        Unknown audio state counts as active. Success increments the control epoch."""
        if target not in self.enabled:
            return Decision(False, 'MODE_NOT_ENABLED')
        if target is self._mode:
            return Decision(False, 'ALREADY_IN_MODE')
        if audio_active is not False:
            return Decision(False, 'AUDIO_ACTIVE')
        if target is Mode.PERFORMANCE:
            try:
                joined = bool(quiesce_creative()) if quiesce_creative is not None else False
            except Exception:
                joined = False
            if not joined:
                return Decision(False, 'CANNOT_QUIESCE')
        self._mode = target
        self._epoch += 1
        return Decision(True)

    def admit(self, command: str, *, edge_epoch: int) -> Decision:
        """Central admission of a semantic command. `edge_epoch` is the epoch in force when its physical edge
        occurred: anything from another epoch (a press held across a transition, a replayed event) is stale."""
        if edge_epoch != self._epoch:
            return Decision(False, 'STALE_EPOCH')
        if command in ADMITTED_COMMANDS[self._mode]:
            return Decision(True)
        known = any(command in s for s in ADMITTED_COMMANDS.values())
        return Decision(False, 'MODE_NOT_ADMITTED' if known else 'COMMAND_NOT_ADMITTED')
