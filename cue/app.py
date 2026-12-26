"""Application boundary: the one place where operator commands and playback
events are serialized onto the authoritative CueEngine.

Controllers (terminal and USB HID) call execute()/snapshot(); the
playback adapter reports through on_playback_event(). Neither contains cue rules.
"""
import logging
import threading
import time
from dataclasses import dataclass

from . import logs
from .modes import Mode, ModeState
from .normalization import GainPlan, GainState, NormalizationPolicy
from .setlist import Cue, Discovery
from .state import CueEngine, State
from .status import AudioStatus, ControllerStatus, ImportOutcome, ImportStatus, StorageStatus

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
    setlist_id: str | None = None   # cache generation id (fingerprint) of the loaded setlist, if cached
    import_status: ImportStatus | None = None
    storage: StorageStatus | None = None
    controller: ControllerStatus | None = None   # None: no controller configured
    audio: AudioStatus | None = None
    previous_filename: str | None = None
    import_outcome: ImportOutcome | None = None   # last import result this session (survives source removal)
    setlist_confirmed: bool = False   # an import in this run activated or confirmed the active setlist


@dataclass(frozen=True)
class Outcome:
    accepted: bool
    message: str


class CueApp:
    def __init__(self, player=None, *, modes: ModeState | None = None):
        self.engine = CueEngine()
        # ADR 0016: PERFORMANCE only; boot is always silent PERFORMANCE. The deployed appliance never passes
        # `modes`; only isolated simulations inject a ModeState that enables further modes.
        self._modes = modes if modes is not None else ModeState()
        self.player = player  # needs play(session, path), stop(session)
        self._lock = threading.RLock()
        self._transactions: set[object] = set()   # admitted idle-only transactions (controller boundary); see below
        self._foreground_probe = None   # quick, in-memory: is a non-playback foreground operation active? (simulation only)
        self._cues: tuple[Cue, ...] = ()
        self._source: str | None = None
        self._warnings: tuple[str, ...] = ()
        self._listeners: list = []
        self._started_at: float | None = None
        self._shutdown = False
        self._setlist_id: str | None = None
        self._import: ImportStatus | None = None
        self._storage: StorageStatus | None = None
        self._controller: ControllerStatus | None = None
        self._audio: AudioStatus | None = None
        self._outcome: ImportOutcome | None = None
        self._confirmed = False
        # ADR 0022: None means normalisation is off and playback is exactly the legacy unity path. When a policy is
        # enabled, GO needs a playable decision for the cue in the plan pinned to the ACTIVE setlist.
        self._norm: NormalizationPolicy | None = None
        self._plan: GainPlan | None = None
        self._refused: GainPlan | None = None        # the last candidate the policy refused (inspection only)
        self._norm_activity: tuple[str, str | None] = ('disabled', None)
        self._session_gain: float | None = None      # attenuation pinned to the current session
        self.audio_gate = None   # callable -> None | reason; GO is rejected, state unchanged, while it returns a reason

    def subscribe(self, listener) -> None:
        """listener(snapshot) is called after every state change, under the app lock; keep it quick."""
        self._listeners.append(listener)

    def attach_player(self, player) -> None:
        self.player = player

    # -- queries ---------------------------------------------------------------
    def snapshot(self) -> Snapshot:
        with self._lock:
            return self._snapshot()

    def try_snapshot(self, timeout: float) -> Snapshot | None:
        """Like snapshot() but gives up after `timeout` seconds (None): lets a publisher notice a stalled
        application instead of republishing an old state as fresh."""
        if not self._lock.acquire(timeout=timeout):
            return None
        try:
            return self._snapshot()
        finally:
            self._lock.release()

    def _snapshot(self) -> Snapshot:
        e = self.engine
        has = bool(e.cues) and e.state != State.EMPTY
        cue = self._cues[e.index] if has else None
        nxt = self._cues[e.index + 1] if has and e.index + 1 < len(self._cues) else None
        prv = self._cues[e.index - 1] if has and e.index > 0 else None
        progress = None
        if e.state == State.PLAYING and self._started_at and cue and cue.duration:
            progress = min(1.0, (time.monotonic() - self._started_at) / cue.duration)
        return Snapshot(e.state, e.session, e.index + 1 if has else None, len(self._cues),
                        cue.filename if cue else None, nxt.filename if nxt else None,
                        cue.duration if cue else None, progress, e.error, self._source, self._warnings,
                        self._setlist_id, self._import, self._storage, self._controller, self._audio,
                        prv.filename if prv else None, self._outcome, self._confirmed)

    # -- loudness normalisation (ADR 0022) -----------------------------------------------
    def configure_normalization(self, policy: NormalizationPolicy) -> None:
        """Called once at startup with the validated policy; a running appliance never changes it (a policy
        change is a configuration change that takes effect at the next start and re-plans while idle)."""
        with self._lock:
            self._norm = policy if policy.enabled else None
            self._norm_activity = ('idle', None) if policy.enabled else ('disabled', None)

    @property
    def normalization_enabled(self) -> bool:
        with self._lock:
            return self._norm is not None

    def set_gain_plan(self, plan: GainPlan) -> bool:
        """Pin a gain plan to the ACTIVE setlist. Idle only: a plan never changes under a running cue, so the
        gain of a session cannot move. Refused (nothing changes) when playback is active, the plan was made for
        another setlist or another policy revision, or normalisation is off."""
        with self._lock:
            if (self._shutdown or self._norm is None or self.engine.active or plan.setlist_id != self._setlist_id
                    or plan.policy_revision != self._norm.revision):
                return False
            self._plan = plan
            self._changed()
            return True

    def plan_current(self) -> bool:
        """True when the active setlist already has a plan for the current policy revision (or it is off)."""
        with self._lock:
            return (self._norm is None or (self._plan is not None and self._plan.setlist_id == self._setlist_id
                                           and self._plan.policy_revision == self._norm.revision
                                           and self._plan.complete))

    def set_normalization_activity(self, state: str, detail: str | None = None) -> None:
        with self._lock:
            if self._norm is not None:
                self._norm_activity = (state, detail)

    def set_refused_plan(self, plan: GainPlan | None) -> None:
        with self._lock:
            self._refused = plan

    def _gain_for(self, cue: Cue) -> tuple[str | None, float]:
        """(refusal reason, pinned attenuation) for GO on `cue`. In-memory only; called under the lock."""
        p = self._norm
        if p is None:
            return None, 0.0
        plan = self._plan
        d = (plan.for_file(cue.filename) if plan is not None and plan.setlist_id == self._setlist_id
             and plan.policy_revision == p.revision else None)
        if d is None:
            return f'level policy: {cue.filename} has no analysed gain yet; GO refused, cue stays armed', 0.0
        if not d.playable:
            return (f'level policy: {cue.filename} is {d.state.value}'
                    + (f' ({d.reason})' if d.reason else '') + '; GO refused, cue stays armed'), 0.0
        return None, d.gain_db

    def normalization_view(self, limit: int = 128) -> dict:
        """Read-only, bounded inspection of the policy, the gains pinned to the active setlist and the last
        refused candidate (per asset: state, measured values, effective gain, policy revision). In memory only."""
        with self._lock:
            p, plan, refused = self._norm, self._plan, self._refused
            activity, detail = self._norm_activity
            names = [c.filename for c in self._cues]
            playing = self._session_gain if self.engine.active else None
            sid = self._setlist_id
            ok = plan is not None and plan.setlist_id == sid and p is not None and plan.policy_revision == p.revision

        def row(d):
            return {'filename': d.filename, 'state': d.state.value, 'gain_db': d.gain_db, 'lufs': d.lufs,
                    'true_peak_dbtp': d.true_peak_dbtp, 'reason': d.reason, 'policy_revision': d.policy_revision,
                    'measurement_valid': d.ceiling_verified, 'digest': d.digest[:12] if d.digest else None,
                    'method': d.method, 'tool': d.tool, 'true_peak_bound_dbtp': d.true_peak_bound_dbtp,
                    'note': d.note}
        if p is None:
            return {'enabled': False, 'activity': {'state': 'disabled', 'detail': None}, 'policy': None,
                    'setlist': sid[:12] if sid else None, 'satisfied': None, 'assets': [], 'refused': [],
                    'truncated': False, 'playing_gain_db': playing}
        by = {d.filename: d for d in plan.decisions} if ok else {}
        rows = [row(by[n]) if n in by else
                {'filename': n, 'state': GainState.MISSING.value, 'gain_db': 0.0, 'lufs': None, 'true_peak_dbtp': None,
                 'reason': 'not analysed yet', 'policy_revision': p.revision, 'measurement_valid': False,
                 'digest': None, 'method': None, 'tool': None, 'true_peak_bound_dbtp': None, 'note': None}
               for n in names]
        return {'enabled': True, 'activity': {'state': activity, 'detail': detail},
                'policy': {'target_lufs': p.target_lufs, 'true_peak_ceiling_dbtp': p.true_peak_ceiling_dbtp,
                           'revision': p.revision, 'bypass_count': len(p.bypass)},
                'setlist': sid[:12] if sid else None, 'satisfied': bool(ok and plan.satisfied),
                'assets': rows[:limit], 'truncated': len(rows) > limit,
                'refused': [row(d) for d in refused.decisions[:limit]] if refused else [],
                'playing_gain_db': playing}

    # -- setlist ---------------------------------------------------------------
    def load_setlist(self, d: Discovery, setlist_id: str | None = None) -> bool:
        """Activate a validated setlist. Refused (previous one retained) during playback or if empty."""
        return self.activate_setlist(lambda: d, setlist_id)

    def activate_setlist(self, commit, setlist_id: str | None = None, plan: GainPlan | None = None) -> bool:
        """The single activation point. `commit()` (may persist the cache state) runs under the app lock
        and only when playback is idle, so a GO can never interleave with the swap; it returns the
        Discovery to load. Returns False, changing nothing, if playback is active, after shutdown, if
        `commit` raises, or if the setlist is empty. `plan` (ADR 0022) is the gain plan pinned to this setlist; it
        becomes active atomically with the cues, so no cue is ever armed with another setlist's gains."""
        with self._lock:
            if self._shutdown or self.engine.active:
                logs.event(logging.WARNING, 'setlist_rejected', state=self.engine.state.value)
                return False
            try:
                d = commit()
            except Exception as ex:
                logs.event(logging.ERROR, 'setlist_activation_failed', reason=str(ex))
                return False
            if not self.engine.load(tuple(c.filename for c in d.cues)):
                logs.event(logging.WARNING, 'setlist_rejected', source=d.source, cues=len(d.cues),
                           state=self.engine.state.value)
                return False
            self._cues, self._source, self._warnings, self._setlist_id = d.cues, d.source, d.warnings, setlist_id
            self._plan = plan if self._norm is not None else None
            self._refused = None
            logs.event(logging.INFO, 'setlist_activated', source=d.source, cues=len(d.cues), setlist=setlist_id)
            self._changed()
            return True

    @property
    def playback_active(self) -> bool:
        with self._lock:
            return self.engine.active

    @property
    def setlist_id(self) -> str | None:
        with self._lock:
            return self._setlist_id

    def set_import_status(self, status: ImportStatus) -> None:
        with self._lock:
            self._import = status
            if status.state in ('activated', 'unchanged'):
                self._outcome = ImportOutcome(status.state, status.detail)
                self._confirmed = True   # stays true if a later replacement fails: the active setlist was confirmed
            elif status.state in ('failed', 'cancelled', 'ambiguous', 'empty'):
                self._outcome = ImportOutcome(status.state, status.detail, retained=bool(self._cues))
            self._changed()

    def set_storage(self, status: StorageStatus) -> None:
        with self._lock:
            self._storage = status
            self._changed()

    def set_audio_status(self, status: AudioStatus) -> None:
        with self._lock:
            self._audio = status
            self._changed()

    def set_controller_status(self, status: ControllerStatus) -> None:
        with self._lock:
            self._controller = status
            self._changed()

    # -- modes (ADR 0016) -----------------------------------------------------------
    @property
    def mode(self) -> Mode:
        with self._lock:
            return self._modes.mode

    @property
    def control_epoch(self) -> int:
        with self._lock:
            return self._modes.epoch

    def request_mode(self, target, *, quiesce_creative=None) -> Outcome:
        """Explicit idle-only mode change. Only PERFORMANCE is enabled, so every request is refused today;
        the mechanism (epoch, admission, quiescence) exists for the milestones that add CREATIVE/MANAGEMENT.
        `quiesce_creative` is the hook a creative capability would supply to cancel and join its work before
        PERFORMANCE is re-entered (None: nothing can be quiesced, the transition is refused).
        Never starts audio and never alters the cue state."""
        with self._lock:
            if self._transactions:
                # an admitted idle-only transaction (for example a configuration change) is still outstanding:
                # the mode it was admitted in must not change until it has finished or failed
                logs.event(logging.INFO, 'mode_request_refused', mode=repr(target)[:40], reason='NOT_IDLE')
                return Outcome(False, 'NOT_IDLE')
            d = self._modes.request(target, audio_active=self.engine.active or self._foreground_active(),
                                    quiesce_creative=quiesce_creative)
            if not d.accepted:
                logs.event(logging.INFO, 'mode_request_refused', mode=repr(target)[:40], reason=d.reason)
            return Outcome(d.accepted, d.reason or 'MODE_CHANGED')

    def set_foreground_probe(self, probe) -> None:
        """Register the quick, in-memory, non-blocking predicate that says whether a creative foreground
        operation (capture, audition, foreground generation) is active. The deployed appliance registers none, so
        its behaviour is unchanged. While the predicate holds, `request_mode` is refused (AUDIO_ACTIVE): a mode
        change is never an implicit STOP, and no caller, protocol or otherwise, can bypass the rule."""
        with self._lock:
            self._foreground_probe = probe

    def _foreground_active(self) -> bool:
        probe = self._foreground_probe
        return bool(probe()) if probe is not None else False

    def begin_transaction(self):
        """Register one admitted idle-only transaction with the arbitration boundary and return its ticket (or
        None when the appliance is not safely quiet). While any ticket is outstanding `request_mode` is refused
        (NOT_IDLE), so the mode the transaction was admitted in cannot change underneath it. A ticket only counts
        work: it never starts, stops or advances anything, and the physical path ignores it. The caller must call
        `end_transaction` on every completion path."""
        with self._lock:
            if self.engine.active or self._foreground_active():
                return None
            ticket = object()
            self._transactions.add(ticket)
            return ticket

    def end_transaction(self, ticket) -> None:
        with self._lock:
            self._transactions.discard(ticket)

    @property
    def transactions_active(self) -> int:
        with self._lock:
            return len(self._transactions)

    def atomically(self, fn):
        """Run `fn()` while holding the one arbitration lock, so that a decision based on mode, epoch and cue
        state and the effect that follows cannot interleave with a physical command or a playback event.
        `fn` must be quick, in-memory and non-blocking: no I/O, no waiting on another thread. Used by the
        controller protocol boundary; ordinary playback never calls it."""
        with self._lock:
            return fn()

    # -- commands ----------------------------------------------------------------
    def execute(self, command: str, epoch: int | None = None) -> Outcome:
        """`epoch` (optional) is the control epoch in force when the physical edge occurred; a command from an
        earlier epoch is rejected before it reaches the engine. Omitted, it means "now"."""
        command = command.lower()
        if command not in COMMANDS:
            return Outcome(False, f'unknown command: {command}')
        with self._lock:
            adm = self._modes.admit(command, edge_epoch=self._modes.epoch if epoch is None else epoch)
            if not adm.accepted:
                logs.event(logging.INFO, 'command_not_admitted', command=command, reason=adm.reason)
                return Outcome(False, adm.reason)
            e = self.engine
            before = (e.state, e.index)
            if command == 'go' and e.state == State.READY and self.audio_gate and not self._shutdown:
                reason = self.audio_gate()
                if reason:   # no audio output: reject before any transition so the cue stays armed
                    logs.event(logging.WARNING, 'command_rejected', command=command, reason=reason)
                    return Outcome(False, reason)
            gain = 0.0
            if command == 'go' and e.state == State.READY and self._norm is not None and not self._shutdown:
                reason, gain = self._gain_for(self._cues[e.index])   # decided and pinned BEFORE the cue starts
                if reason:
                    logs.event(logging.WARNING, 'command_rejected', command=command, reason='level policy')
                    return Outcome(False, reason)
            if self._shutdown:
                intent = None
            else:
                intent = e.command(command)
            if intent == 'play':
                cue = self._cues[e.index]
                logs.event(logging.INFO, 'command', command=command, state=e.state.value, session=e.generation)
                self._session_gain = gain
                self._changed()
                try:
                    if gain:
                        self.player.play(e.generation, cue.path, gain_db=gain)
                    else:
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
