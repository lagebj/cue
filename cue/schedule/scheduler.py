"""The authoritative deterministic scheduler of ONE cue instance on ONE sample-frame timeline (ADR 0019, spec 6.4).

Conventions (normative; docs/SCHEDULING.md):

* Frame 0 is the instant of GO for this instance. All layer starts are frames on this one timeline; there is no wall clock,
  no per-layer or per-bus timer, no thread. Time advances only when the driver calls `run_until`.
* `run_until(t)` processes and returns every event with frame < t and none other: an event at frame f belongs to the block
  [t0, t1) with t0 <= f < t1, so no boundary event is lost or duplicated by any partition of the timeline into blocks.
* A layer that starts at frame s occupies [s, s + length): its first sounding frame is s and the `layer_end` event is at
  s + length, the first frame at which it is silent.
* Events on one frame are processed in this order, then by layer order in the plan, then by submission order:
  END (natural end, release end, empty-cue completion) < COMMAND (stop, abort, fail) < SEAM (intro end, loop seam, release at
  a boundary) < START. So a layer ending at f has ended before a STOP at f; a STOP at f cancels a start at f and pre-empts a
  seam at f.
* A command takes effect at an explicit frame `at` >= `position` (frames below position are already processed: LateCommand).
* Loops are never expanded: one live event per layer exists at any time, so queue size is bounded by the layer count whatever
  the cue duration. The scheduler keeps no history; events are returned to the caller (or streamed to its `sink`), which owns them.
* Bounded state: at most one live command per kind (stop, abort, fail) exists, the EARLIEST submitted frame standing (a later or
  equal duplicate is superseded, an earlier one replaces it), so a command flood can neither grow the queue nor starve STOP or
  abort. Superseded entries (a retimed start, a replaced command) are compacted whenever the queue exceeds 2 * layers + 8.
* `settle_ends(at)` is the ordering authority for a driver that is about to submit a command at `at`: it processes everything
  before `at` and the END-phase events at `at`, so the driver (and the engine it feeds) sees a completion that precedes the
  command before deciding what the command means.

The scheduler decides WHEN and WHAT (frames, source positions, release windows); it neither renders nor talks to a device.
"""
import heapq
from dataclasses import dataclass
from enum import IntEnum

from cue.domain.model import DomainError, Termination

from . import plan as P


class Phase(IntEnum):
    END = 0
    COMMAND = 1
    SEAM = 2
    START = 3


class LateCommand(ValueError):
    """A command was timestamped before frames the scheduler has already processed."""


@dataclass(frozen=True)
class Event:
    frame: int
    kind: str
    layer_id: str | None = None
    detail: str | None = None          # human-readable diagnostics only: never parsed, never a lifecycle decision
    cause: str | None = None           # structured: on cue_failed one of FAIL_CAUSES

FAIL_CAUSES = ('failure', 'abort_failure', 'abort_timeout')   # a cue failure, a failure while aborting, an unacknowledged abort


class _Layer:
    __slots__ = ('spec', 'order', 'state', 'start', 'ver', 'release_at', 'release_end')

    def __init__(self, spec, order):
        self.spec, self.order, self.state, self.start, self.ver = spec, order, 'pending', None, 0
        self.release_at = self.release_end = None


TERMINAL = ('complete', 'settled', 'aborted', 'failed')


class CueScheduler:
    def __init__(self, plan: P.CuePlan, generation: int = 0, starter=None):
        v = P.validate_plan(plan)
        if v:
            raise DomainError(v)
        self.plan, self.generation = plan, generation
        self._starter = starter      # optional starter(kind, layer_id, frame) -> bool: the executor's acceptance of a start or release
        self.position = 0
        self.state = 'running'      # running | stopping | aborting | complete | settled | aborted | failed
        self.stop_frame = self.abort_frame = None
        self._seq = 0
        self._cmd_live: dict = {}        # kind -> (frame, seq) of the one live command of that kind
        self._heap: list = []
        self._layers = {s.layer_id: _Layer(s, i) for i, s in enumerate(plan.layers)}
        for lay in self._layers.values():
            self._push(lay.spec.offset_frames, Phase.START, lay, 'start')
        if not self._layers:
            self._push(0, Phase.END, None, 'empty')

    # ---- observation ----------------------------------------------------------------------------------------------------------
    @property
    def terminal(self) -> bool:
        return self.state in TERMINAL

    @property
    def next_event_frame(self) -> int | None:
        return self._heap[0][0] if self._heap else None

    @property
    def queued(self) -> int:
        return len(self._heap)

    @property
    def release_deadline(self) -> int | None:
        return None if self.stop_frame is None else self.stop_frame + self.plan.release_bound_frames

    @property
    def abort_deadline(self) -> int | None:
        return None if self.abort_frame is None else self.abort_frame + self.plan.abort_bound_frames

    def layer_state(self, layer_id: str) -> str:
        return self._layers[layer_id].state

    def layer_start(self, layer_id: str) -> int | None:
        return self._layers[layer_id].start

    @property
    def phase(self) -> str:
        """Active-state view: 'silent' (nothing sounds but a required start is still pending: deliberate silence, NOT completion),
        'sounding', 'releasing', 'settling' (after STOP or abort, awaiting the last release or acknowledgement) or the terminal state."""
        if self.state in TERMINAL:
            return self.state
        st = {l.state for l in self._layers.values()}
        if 'releasing' in st or self.state in ('stopping', 'aborting'):
            return 'releasing' if 'releasing' in st or 'sounding' in st else 'settling'
        if 'sounding' in st:
            return 'sounding'
        return 'silent'

    # ---- driving ----------------------------------------------------------------------------------------------------------------
    def _push(self, frame, phase, lay, kind):
        self._seq += 1
        heapq.heappush(self._heap, (frame, int(phase), -1 if lay is None else lay.order, self._seq, kind,
                                    None if lay is None else lay.spec.layer_id, None if lay is None else lay.ver, None))
        self._compact()

    def _push_cmd(self, frame, kind, layer_id=None, reason=None):
        self._seq += 1
        self._cmd_live[kind] = (frame, self._seq)
        heapq.heappush(self._heap, (frame, int(Phase.COMMAND), -1, self._seq, kind, layer_id, None, reason))
        self._compact()

    def _clear(self):
        self._heap.clear()
        self._cmd_live.clear()

    def _compact(self):
        if len(self._heap) > 2 * len(self._layers) + 8:
            self._purge()

    def _step(self, out) -> None:
        frame, phase, _, seq, kind, lid, ver, reason = heapq.heappop(self._heap)
        if phase == Phase.COMMAND:
            if self._cmd_live.get(kind) != (frame, seq):
                return              # superseded by an earlier command of the same kind
            del self._cmd_live[kind]
        lay = self._layers.get(lid) if lid else None
        if lay is not None and ver is not None and ver != lay.ver:
            return                  # superseded by a later decision for this layer
        self._process(frame, kind, lay, reason, out)

    def run_until(self, target: int, sink=None) -> tuple:
        """Process and return every event with frame < target. Idempotent for a target not beyond `position`. With a `sink`
        each event is handed to it as it happens and nothing is collected, so a very large advance holds no event list."""
        _frame(target, 'target')
        out: list = []
        while self._heap and self._heap[0][0] < target:
            self._step(out)
            if sink and out:
                for e in out:
                    sink(e)
                out.clear()
        self.position = max(self.position, target)
        return tuple(out)

    def settle_ends(self, at: int) -> tuple:
        """Process everything before frame `at` and the END-phase events AT `at` (natural ends, release ends), none of the later
        phases. The documented order is END < COMMAND, so a driver about to apply a command at `at` calls this first: it then
        knows whether the cue already completed or settled, and a command that coincides with a completion is never applied to
        a cue that has already ended."""
        _frame(at, 'at')
        out: list = []
        while self._heap and (self._heap[0][0] < at or (self._heap[0][0] == at and self._heap[0][1] == Phase.END)):
            self._step(out)
        self.position = max(self.position, at)
        return tuple(out)

    def _command(self, at, kind, layer_id=None, reason=None) -> bool:
        _frame(at, 'at')
        if at < self.position:
            raise LateCommand(f'frame {at} is before the processed position {self.position}')
        if self.terminal:
            return False
        live = self._cmd_live.get(kind)
        if live is not None and live[0] <= at:
            return True            # an earlier or equal command of this kind already stands: this one is superseded
        self._push_cmd(at, kind, layer_id, reason)
        return True

    def stop(self, at: int) -> bool:
        """Operator STOP at frame `at`: cancel every pending start permanently and release every sounding layer per its authored
        release. Returns False (changing nothing) once the instance is terminal."""
        return self._command(at, 'stop')

    def abort(self, at: int) -> bool:
        """Hard abort REQUEST at frame `at`: all pending starts are cancelled and no layer can start again; every sounding layer is
        marked for silencing. Termination is not reported until `acknowledge_abort`."""
        return self._command(at, 'abort')

    def fail(self, layer_id: str | None, at: int, reason: str) -> bool:
        """A required layer (or the engine, layer_id None) failed at frame `at`: the whole cue fails, never partially."""
        if layer_id is not None and layer_id not in self._layers:
            raise KeyError(layer_id)
        return self._command(at, 'fail', layer_id, reason)

    def acknowledge_abort(self, at: int) -> tuple:
        """The backend confirms silence for the aborted instance at frame `at`. Only now does the cue count as aborted."""
        if self.state != 'aborting' or at < self.abort_frame:
            return ()
        self.position, self.state = max(self.position, at), 'aborted'
        self._clear()
        return (Event(at, 'abort_acknowledged'),)

    def expire(self, frame: int) -> tuple:
        """The driver reports that `frame` has been reached; an unacknowledged abort past its bound is a failure, never silence."""
        if self.state == 'aborting' and frame >= self.abort_deadline:
            self.state, self.position = 'failed', max(self.position, frame)
            return (Event(frame, 'cue_failed', None, 'abort unconfirmed', 'abort_timeout'),)
        return ()

    def retime_pending_start(self, layer_id: str, frame: int) -> None:
        """V5T SEAM, no production caller: move a layer whose start is still pending to another frame at or after `position`.
        Everything else (ordering, cancellation, release, bounds) is unchanged, so a later timing layer can resolve a
        musically relative start into frames without replacing the timeline."""
        _frame(frame, 'frame')
        lay = self._layers[layer_id]
        if lay.state != 'pending' or self.terminal or frame < self.position:
            raise LateCommand(f'start of {layer_id} cannot be moved')
        lay.ver += 1
        self._push(frame, Phase.START, lay, 'start')

    # ---- processing -------------------------------------------------------------------------------------------------------------
    def _process(self, f, kind, lay, reason, out):
        emit = lambda k, l=None, d=None: out.append(Event(f, k, l.spec.layer_id if l else None, d))
        if kind == 'start' and self._starter and not self._starter('start', lay.spec.layer_id, f):
            self._do_fail(f, lay, 'required layer failed to start', out)
        elif kind == 'start':
            lay.state, lay.start = 'sounding', f
            emit('layer_start', lay)
            self._next(lay, f)
        elif kind == 'seam':
            t = f - lay.start
            intro = P.parts(lay.spec)[0]
            emit('seam', lay, 'intro_end' if intro and t == intro else f'loop:{(t - intro) // P.parts(lay.spec)[1]}')
            self._next(lay, f)
        elif kind == 'end':
            lay.state = 'ended'
            emit('layer_end', lay)
            self._after_layer(f, out)
        elif kind == 'release_end':
            lay.state = 'ended'
            emit('layer_released', lay)
            self._after_layer(f, out)
        elif kind == 'release_begin':
            self._begin_release(f, lay, 'boundary', out)
        elif kind == 'empty':
            self.state = 'complete'
            emit('cue_complete')
        elif kind == 'stop':
            self._do_stop(f, out)
        elif kind == 'abort':
            self._do_abort(f, out)
        elif kind == 'fail':
            self._do_fail(f, lay, reason, out)

    def _next(self, lay, f):
        """Queue the ONE next event of a sounding layer: its next seam after frame f if any, else its natural end."""
        seam = P.seam_at_or_after(lay.spec, f - lay.start + 1)
        end = P.body_end(lay.spec)
        if seam is not None:
            self._push(lay.start + seam, Phase.SEAM, lay, 'seam')
        elif end is not None:
            self._push(lay.start + end, Phase.END, lay, 'end')

    def _after_layer(self, f, out):
        if any(l.state in ('pending', 'sounding', 'releasing') for l in self._layers.values()):
            return
        if self.state == 'running':
            self.state = 'complete'
            self._clear()
            out.append(Event(f, 'cue_complete'))
        elif self.state == 'stopping':
            self._settle(f, out)

    def _settle(self, f, out):
        self.state = 'settled'
        self._clear()
        out.append(Event(f, 'cue_settled', None,
                         'released' if self.plan.cue.termination is Termination.OPERATOR_ENDED else 'stopped'))

    def _begin_release(self, f, lay, how, out):
        spec = lay.spec
        if self._starter and not self._starter('release', spec.layer_id, f):
            self._do_fail(f, lay, 'required layer failed to release', out)
            return
        length = P.release_length(spec)
        lay.state, lay.release_at = 'releasing', f
        out.append(Event(f, 'release_begin', spec.layer_id, how))
        lay.ver += 1
        end = f + length
        natural = None if P.body_end(spec) is None else lay.start + P.body_end(spec)
        outro = P.parts(spec)[3]
        if not outro and natural is not None and natural < end:
            lay.release_end = natural          # the content runs out before the fade completes
            self._push(natural, Phase.END, lay, 'end')
            return
        lay.release_end = end
        if length == 0:
            lay.state = 'ended'
            out.append(Event(f, 'layer_released', spec.layer_id))
            self._after_layer(f, out)
        else:
            self._push(end, Phase.END, lay, 'release_end')

    def _do_stop(self, f, out):
        if self.state != 'running':
            return
        self.state, self.stop_frame = 'stopping', f
        out.append(Event(f, 'stop_requested'))
        for lay in self._layers.values():
            if lay.state == 'pending':
                lay.state, lay.ver = 'cancelled', lay.ver + 1
                out.append(Event(f, 'layer_cancelled', lay.spec.layer_id))
            elif lay.state == 'sounding':
                if lay.spec.stop_at is P.StopAt.IMMEDIATE:
                    self._begin_release(f, lay, 'immediate', out)
                else:
                    b = P.seam_at_or_after(lay.spec, f - lay.start)
                    if b is None:
                        continue                   # no boundary before the natural end: it ends naturally, within the bound
                    lay.ver += 1
                    if lay.start + b == f:
                        self._begin_release(f, lay, 'boundary', out)
                    else:
                        self._push(lay.start + b, Phase.SEAM, lay, 'release_begin')
        self._purge()
        self._after_layer(f, out)

    def _purge(self):
        live = {l.spec.layer_id: l.ver for l in self._layers.values()}
        keep = [x for x in self._heap if (self._cmd_live.get(x[4]) == (x[0], x[3]) if x[1] == Phase.COMMAND
                                          else x[6] is None or live.get(x[5]) == x[6])]
        self._heap = keep
        heapq.heapify(self._heap)

    def _do_abort(self, f, out):
        if self.state in TERMINAL or self.state == 'aborting':
            return
        self.state, self.abort_frame = 'aborting', f
        out.append(Event(f, 'abort_requested'))
        for lay in self._layers.values():
            if lay.state == 'pending':
                out.append(Event(f, 'layer_cancelled', lay.spec.layer_id))
                lay.state = 'cancelled'
            elif lay.state in ('sounding', 'releasing'):
                out.append(Event(f, 'layer_silenced', lay.spec.layer_id))
                lay.state = 'silenced'
            lay.ver += 1
        self._clear()

    def abandon(self, at: int) -> None:
        """The executor itself failed and cannot be driven further: finish this instance as failed WITHOUT processing any event, so it
        depends on nothing that may have caused the failure. Every layer is marked silenced or cancelled; the caller owns the
        question of whether silence is confirmed."""
        if self.terminal:
            return
        self.state, self.position = 'failed', max(self.position, at)
        for l in self._layers.values():
            if l.state in ('pending', 'sounding', 'releasing'):
                l.state = 'cancelled' if l.state == 'pending' else 'silenced'
            l.ver += 1
        self._clear()

    def _do_fail(self, f, lay, reason, out):
        if self.state in ('complete', 'settled', 'aborted', 'failed'):
            return
        was_abort = self.state == 'aborting'
        self.state = 'failed'
        for l in self._layers.values():
            if l.state == 'pending':
                out.append(Event(f, 'layer_cancelled', l.spec.layer_id))
            elif l.state in ('sounding', 'releasing'):
                out.append(Event(f, 'layer_silenced', l.spec.layer_id))
            if l.state in ('pending', 'sounding', 'releasing'):
                l.state = 'silenced' if l.state != 'pending' else 'cancelled'
            l.ver += 1
        self._clear()
        out.append(Event(f, 'cue_failed', lay.spec.layer_id if lay else None,
                         ('abort failed: ' if was_abort else '') + (reason or 'failure'), 'abort_failure' if was_abort else 'failure'))


def _frame(v, name):
    if not P._frames_ok(v):
        raise ValueError(f'{name} must be a non-negative integer frame within the bound, not {v!r}')
