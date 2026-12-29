"""The experimental physical executor: drives the EXISTING V5 lifecycle (`SimulatedPlayback`: ADR 0018 engine, ADR 0019 admission,
the one `CueScheduler`) and moves the scheduler-timed frames to an explicitly opened `OutputDevice`.

What it adds, and nothing else:
  * opening the device explicitly (never at import, never at GO, never by reconnection) and refusing unless the device granted exactly
    the rate, channel count and format the admitted route needs;
  * a bounded block pump: render one block from the scheduler-driven backend (gain is applied there, once), interleave, write;
  * honest reports: an underrun, a stalled or lost device is a controlled whole-cue failure; the abort acknowledgement and every
    late confirmation of silence come from the DEVICE's own answer to `drop()`, never from a presumption.

It defines no cue state, timing, gain, routing or termination policy and is not a second scheduler. OD-V5T-7 (isolation of a failing
OPTIONAL layer) is NOT implemented: `LAYER_ISOLATION_SUPPORTED` is False, so every executor failure is the established controlled whole-cue
failure (docs/PHYSICAL-PLAYBACK.md "Optional-layer failure isolation").
"""
import time
from dataclasses import dataclass, field

from cue.schedule.devices import admit
from cue.schedule.sim import Faults, GoResult, SimulatedPlayback

from . import output as O
from . import pcm

LAYER_ISOLATION_SUPPORTED = False
DEFAULT_BLOCK_FRAMES = 256
DEFAULT_QUEUE_BLOCKS = 3


@dataclass
class PumpStats:
    """Counters and maxima only (bounded; nothing grows with playback time)."""
    blocks: int = 0
    frames_rendered: int = 0
    deadline_misses: int = 0
    max_block_s: float = 0.0
    total_block_s: float = 0.0
    cpu_s: float = 0.0
    stop_queue_frames: int | None = None       # device queue depth at the moment of the last STOP: the digital STOP-to-audible floor
    failures: list = field(default_factory=list)   # at most MAX_FAILURES reasons

    MAX_FAILURES = 8

    def fail(self, reason: str) -> None:
        if len(self.failures) < self.MAX_FAILURES:
            self.failures.append(reason)

    def as_dict(self) -> dict:
        d = dict(self.__dict__)
        d['failures'] = list(self.failures)
        return d


class PhysicalPlayback:
    def __init__(self, playback: SimulatedPlayback, device, params: O.OpenParams, *, block_frames: int = DEFAULT_BLOCK_FRAMES,
                 queue_blocks: int = DEFAULT_QUEUE_BLOCKS):
        if not isinstance(playback.faults, Faults) or playback.faults.abort_ack_delay is not None or not playback.faults.stop_all_fails:
            # the simulated presumptions would acknowledge silence the device never confirmed: refuse to run on them
            raise ValueError('a physical executor needs Faults(abort_ack_delay=None, stop_all_fails=True): silence comes from the device only')
        if not (isinstance(block_frames, int) and 16 <= block_frames <= pcm.MAX_BLOCK_FRAMES and isinstance(queue_blocks, int) and 1 <= queue_blocks <= 16):
            raise ValueError('block and queue sizes out of range')
        self.pb, self.device, self.params = playback, device, params
        self.block, self.queue_blocks = block_frames, queue_blocks
        self.granted: O.Granted | None = None
        self.stats = PumpStats()
        self._rendered = 0
        self._route: tuple = ()
        self._ended = False
        self.output_failed = False

    # -- explicit device ownership ------------------------------------------------------------------------------------------------
    def open(self) -> O.Granted:
        """Open the named device. Operator action only: nothing calls this implicitly, and it never starts audio (a stream written to
        nothing is silent). The granted parameters must equal the requested ones, otherwise the device is closed again."""
        g = self.device.open(self.params)
        try:
            O.verify_granted(self.params, g)
        except O.ParametersMismatch:
            self.device.close()
            raise
        self.granted, self.output_failed = g, False
        return g

    def close(self) -> None:
        self.device.close()
        self.granted = None

    # -- GO ---------------------------------------------------------------------------------------------------------------------
    def go(self) -> GoResult:
        """Refuses, before any state change or sound, unless: the device is open and healthy, the previous cue has finished draining,
        and the ADMITTED route fits the stream that was actually granted."""
        pb = self.pb
        if self.granted is None or self.output_failed:
            return GoResult(False, 'refused before audio: OUTPUT_NOT_OPEN')
        if self.draining():
            return GoResult(False, 'refused before audio: OUTPUT_STILL_DRAINING')
        eng = pb.engine
        plan = pb.plans.get(eng.cues[eng.index].cue_id) if eng.cues and hasattr(pb.plans, 'get') else None
        if plan is not None:
            adm = admit(plan, pb.status(), pb.profiles, pb.purpose)
            if adm.ok and (adm.profile.channels != self.granted.channels or plan.rate != self.granted.rate):
                return GoResult(False, 'refused before audio: STREAM_MISMATCH', adm)
        res = pb.go()
        if res.started:
            self._rendered, self._ended, self.stats = 0, False, PumpStats()
            self._route = tuple(res.admission.route)
        return res

    # -- the pump ---------------------------------------------------------------------------------------------------------------
    @property
    def running(self) -> bool:
        s = self.pb.session
        return s is not None and s.active and not self.output_failed

    def draining(self) -> bool:
        """True while frames of the previous instance are still queued in the device."""
        d = self.device.delay_frames()
        return bool(d) if d is not None else False

    def pump(self, max_blocks: int = 1) -> int:
        """Render and write at most `max_blocks` blocks (bounded work per call). Returns the blocks written."""
        done = 0
        while done < max_blocks and self.running:
            if not self._one_block():
                break
            done += 1
        if self.pb.session is not None and not self.pb.session.active and not self._ended and not self.output_failed:
            self._ended = True
        return done

    def _one_block(self) -> bool:
        pb, s, st = self.pb, self.pb.session, self.stats
        budget = self.block / self.params.rate
        c0, t0 = time.process_time(), time.perf_counter()
        a, b = self._rendered, self._rendered + self.block
        if s.now < b:
            pb.advance(b - s.now, collect=False)             # the ONE scheduler decides; events are recorded by the lifecycle
        chans = s.backend.render(a, b)
        self._rendered = b
        try:
            data = pcm.interleave(chans, self.granted.channels, self.block, self.granted.fmt)
            if self.device.delay_frames() is not None and self.device.delay_frames() >= self.queue_blocks * self.block:
                self.device.wait_writable(budget)
            self.device.write(data)
        except O.OutputError as e:
            self._device_failed(e)
            return False
        except pcm.PcmRangeError as e:                        # a sample outside [-1, 1] means the headroom contract was broken
            self._device_failed(O.OutputError(f'sample range violated: {e}'))
            return False
        dt = time.perf_counter() - t0
        st.blocks += 1
        st.frames_rendered += self.block
        st.cpu_s += time.process_time() - c0
        st.total_block_s += dt
        st.max_block_s = max(st.max_block_s, dt)
        if dt > budget:
            st.deadline_misses += 1
        return True

    # -- commands ---------------------------------------------------------------------------------------------------------------
    def stop(self):
        """STOP through the lifecycle. A hard abort (a second STOP while stopping) additionally DROPS the device queue and is acknowledged
        only if the device reports the drop; otherwise the abort stays unacknowledged and fails unconfirmed at its bound."""
        self.stats.stop_queue_frames = self.device.delay_frames()
        intent = self.pb.stop()
        if intent == 'abort':
            if self.device.drop():
                self.pb.acknowledge_abort()
        return intent

    def command(self, name: str):
        if name == 'go':
            return 'play' if self.go().started else None
        if name == 'stop':
            return self.stop()
        return self.pb.command(name)

    def audio_changed(self) -> None:
        """A successful discovery reading no longer lists the bound interface: the lifecycle fails the cue; the device's own answer then
        decides whether silence is confirmed. Reconnection never starts audio."""
        self.pb.audio_changed()
        s = self.pb.session
        if s is not None and not s.active and s.unconfirmed:
            self.output_failed = True
            self.confirm_silence()

    def report_layer_failure(self, layer_id: str, reason: str) -> bool:
        """OD-V5T-7 is NOT implemented: a failing layer, optional or not, is the established controlled WHOLE-CUE failure."""
        self.stats.fail(f'layer {layer_id}: {reason}')
        self.output_failed = True
        ok = self.pb.report_failure(f'layer {layer_id} failed: {reason}')
        self.confirm_silence()
        return ok

    # -- failure and silence ----------------------------------------------------------------------------------------------------
    def _device_failed(self, exc: Exception) -> None:
        self.stats.fail(f'{type(exc).__name__}: {exc}')
        self.output_failed = True
        self.pb.report_failure(f'output failure: {type(exc).__name__}')
        self.confirm_silence()

    def confirm_silence(self) -> bool:
        """Ask the device to discard its queue. Only a device that REPORTS it did so can confirm; the lifecycle then decides whether
        an acknowledgement is owed (a stale, duplicate or unowed one changes nothing). Called once per failure; further attempts are
        explicit operator calls, never an automatic retry loop. CAVEAT: after a lost device the confirmation comes from whatever device is now
        open; this tool cannot prove it is the same hardware, so the operator attests the identity (discovery `compare`) before calling it."""
        if not self.device.drop():
            return False
        return self.pb.late_silence_ack()

    @property
    def silence_confirmed(self) -> bool:
        return self.pb.silence_confirmed

    def finish(self, max_wait_s: float = 1.0) -> bool:
        """After natural completion: wait (bounded) for the device queue to play out, then stop the stream. Returns True when the queue
        reported empty. This is DRIVER evidence of play-out, not a measurement of the analogue output."""
        deadline = time.monotonic() + max_wait_s
        while self.draining() and time.monotonic() < deadline:
            self.device.wait_writable(0.01)
        empty = not self.draining()
        self.device.drop()
        return empty

    def diagnostics(self) -> dict:
        return {'pump': self.stats.as_dict(), 'device': self.device.diagnostics(), 'block_frames': self.block,
                'queue_blocks': self.queue_blocks, 'granted': None if self.granted is None else self.granted.__dict__,
                'layer_isolation_supported': LAYER_ISOLATION_SUPPORTED, 'silence_confirmed': self.silence_confirmed}
