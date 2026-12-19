"""Operator-facing import and storage status (plain data, owned by no single subsystem)."""
from dataclasses import dataclass


@dataclass(frozen=True)
class ImportStatus:
    """state: idle | detected | waiting | scanning | fingerprinting | reserving | copying | verifying |
    validating | pending | activated | unchanged | empty | failed | cancelled | ambiguous | removed"""
    state: str = 'idle'
    detail: str | None = None          # human text: failure reason, ambiguity, warnings
    done: int = 0                      # bytes processed in the current stage
    total: int = 0
    current: str | None = None         # file being processed
    source: str | None = None          # short, non-identifying source description
    pending_id: str | None = None      # fingerprint awaiting activation


@dataclass(frozen=True)
class ImportOutcome:
    """The most recent import RESULT of this application session. Unlike ImportStatus it is not replaced by
    idle/detected/removed, so a rejected USB setlist stays visible after the stick is pulled. A restart forgets it.

    result: activated | unchanged (a success; clears any earlier failure)
            failed | cancelled | ambiguous | empty (nothing was imported)
    retained: a previously active setlist is still the one in use (only meaningful for the failures)."""
    result: str
    detail: str | None = None
    retained: bool = False

    @property
    def ok(self) -> bool:
        return self.result in ('activated', 'unchanged')


@dataclass(frozen=True)
class StorageStatus:
    active_id: str | None = None
    previous_id: str | None = None
    usage: int = 0
    max_total: int = 0
    free: int | None = None
    warnings: tuple[str, ...] = ()     # recovery / cleanup warnings and actions


@dataclass(frozen=True)
class ControllerStatus:
    """Physical controller state, independent of playback state (a disconnect is not a playback failure).

    state: disabled | searching | disconnected | connected | ready | permission_denied | ambiguous |
           grab_failed | sync_lost | error
    `device` is a non-identifying description (name and USB id; never a serial number)."""
    state: str = 'disabled'
    detail: str | None = None
    identity: str | None = None        # configured identity, e.g. "04b3:3108"
    device: str | None = None          # connected device description
    last_command: str | None = None    # last command a press produced, e.g. "GO"
    last_accepted: bool | None = None  # whether the application accepted it


@dataclass(frozen=True)
class AudioStatus:
    """Audio output availability, independent of cue state.

    state: ready (output resolved) | unavailable (no eligible USB interface) | ambiguous (several) | null (dev sink)
    `device` is the explicit ALSA target handed to mpv; `interface` the stable ALSA card id."""
    state: str = 'unavailable'
    selection: str = 'explicit'
    detail: str | None = None
    device: str | None = None
    interface: str | None = None
    interfaces: tuple[str, ...] = ()   # every eligible USB interface found (card ids)
    indeterminate: bool = False        # the ALSA tree could not be read: not evidence that anything was removed
