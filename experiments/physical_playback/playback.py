"""The experimental physical executor: drives the EXISTING V5 lifecycle (`SimulatedPlayback`: ADR 0018 engine, ADR 0019 admission,
the one `CueScheduler`) and moves the scheduler-timed frames to an explicitly opened `OutputDevice`.

What it adds, and nothing else:
  * opening the device explicitly (never at import, never at GO, never by reconnection) and refusing unless the device granted exactly
    the rate, channel count and format the admitted route needs;
  * a bounded block pump: render one block from the scheduler-driven backend (gain is applied there, once), interleave, write;
  * honest reports: an underrun, a stalled or lost device is a controlled whole-cue failure; the abort acknowledgement and every
    late confirmation of silence come from the DEVICE's own answer to `drop()`, never from a presumption;
  * distinct facts, never conflated (`end_facts()`): the scheduler is exhausted; the final block was submitted; the device DRAIN was
    started; the device reported the drain FINISHED; an underrun was seen; the stream was stopped (driver-confirmed); the executor
    acknowledged the end. The engine hears "ended" or "stopped/released" only at the last one (the lifecycle holds the event,
    `SimulatedPlayback(executor_completion=True)`). An output failure before it, including an XRUN, a failed wait or delay query, a
    failed drain or a drain that never finishes, is an error with silence owed, never a completion; a later successful drop may confirm the
    silence (driver-confirmed termination) but never makes the playback successful.

It defines no cue state, timing, gain, routing or termination policy and is not a second scheduler. OD-V5T-7 (isolation of a failing
OPTIONAL layer) is NOT implemented: `LAYER_ISOLATION_SUPPORTED` is False, so every executor failure is the established controlled whole-cue
failure (docs/PHYSICAL-PLAYBACK.md "Optional-layer failure isolation").
"""
import time
from dataclasses import dataclass, field

import math

from cue.schedule.devices import admit
from cue.schedule.sim import Faults, GoResult, SimulatedPlayback

from . import output as O
from . import pcm, signals

LAYER_ISOLATION_SUPPORTED = False
DEFAULT_BLOCK_FRAMES = 256
DEFAULT_QUEUE_BLOCKS = 3
DRAIN_MARGIN_S = 0.5          # beyond the time the granted buffer needs to play out, a queue that has not emptied is a failure


@dataclass
class PumpStats:
    """Counters and maxima only (bounded; nothing grows with playback time)."""
    blocks: int = 0
    frames_rendered: int = 0
    deadline_misses: int = 0
    max_block_s: float = 0.0
    total_block_s: float = 0.0
    cpu_s: float = 0.0
    peak_dbfs: float | None = None             # highest absolute sample written (post gain), for the operator
    scheduler_exhausted: bool = False          # the scheduler produced its last frame
    final_block_submitted: bool = False        # ... and that block was handed to the device
    drain_started: bool = False                # the device was asked to drain
    drained: bool = False                      # the device REPORTED the drain finished
    underrun_seen: bool = False                # an XRUN was observed by any operation (write, wait, delay, drain)
    stopped_confirmed: bool = False            # the driver confirmed the stream stopped (after a finished drain or a drop)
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
                 queue_blocks: int = DEFAULT_QUEUE_BLOCKS, level_ceiling_dbfs: float = signals.MAX_LEVEL_DBFS, drain_timeout_s: float | None = None):
        if not isinstance(playback.faults, Faults) or playback.faults.abort_ack_delay is not None or not playback.faults.stop_all_fails:
            # the simulated presumptions would acknowledge silence the device never confirmed: refuse to run on them
            raise ValueError('a physical executor needs Faults(abort_ack_delay=None, stop_all_fails=True): silence comes from the device only')
        if not getattr(playback, 'executor_completion', False):
            raise ValueError('a physical executor needs SimulatedPlayback(executor_completion=True): the scheduler finishing is not the output finishing')
        if not (isinstance(block_frames, int) and 16 <= block_frames <= pcm.MAX_BLOCK_FRAMES and isinstance(queue_blocks, int) and 1 <= queue_blocks <= 16):
            raise ValueError('block and queue sizes out of range')
        if not (isinstance(level_ceiling_dbfs, (int, float)) and math.isfinite(level_ceiling_dbfs) and level_ceiling_dbfs <= signals.MAX_LEVEL_DBFS):
            raise ValueError(f'the level ceiling cannot exceed the experimental ceiling of {signals.MAX_LEVEL_DBFS} dBFS')
        self.pb, self.device, self.params = playback, device, params
        self.block, self.queue_blocks = block_frames, queue_blocks
        self.ceiling = pcm.dbfs_to_linear(level_ceiling_dbfs)
        self.ceiling_dbfs = level_ceiling_dbfs
        self.drain_timeout_s = drain_timeout_s
        self.granted: O.Granted | None = None
        self.stats = PumpStats()
        self._rendered = 0
        self._gen: int | None = None
        self._deadline: float | None = None
        self._peak = 0.0
        self.output_failed = False
        self.stop_record: dict | None = None        # the STOP command on the scheduler/stream timeline (investigation I05)
        self._t0: float | None = None               # monotonic time of the first write of the instance
        self.timeline: dict = {}

    # -- explicit device ownership ------------------------------------------------------------------------------------------------
    def open(self) -> O.Granted:
        """Open the named device. Operator action only: nothing calls this implicitly, and it never starts audio (a stream written to
        nothing is silent). The OBSERVED parameters must equal the requested ones (rate, channels, format) and lie inside the bounds,
        otherwise the device is closed again."""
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
    def queue_depth(self) -> int | None:
        """The device queue depth for a decision or a report; None when it cannot be read (including an XRUN or a lost device, which are
        counted by the device and reach the failure boundary through the pump). Unknown is never empty."""
        try:
            return self.device.delay_frames()
        except O.OutputError:
            return None

    def go(self) -> GoResult:
        """Refuses, before any state change or sound, unless: the device is open and healthy, no previous instance awaits its end or
        still has frames queued (an unreadable depth is not empty), the ADMITTED route fits the stream that was actually granted, the
        experimental level ceiling holds for every output channel, and the stream could be prepared for a new execution."""
        pb = self.pb
        if self.granted is None or self.output_failed:
            return GoResult(False, 'refused before audio: OUTPUT_NOT_OPEN')
        if pb.awaiting_executor:
            return GoResult(False, 'refused before audio: OUTPUT_STILL_DRAINING')
        d = self.queue_depth()
        if d is None:
            return GoResult(False, 'refused before audio: OUTPUT_QUEUE_UNKNOWN')
        if d > 0:
            return GoResult(False, 'refused before audio: OUTPUT_STILL_DRAINING')
        eng = pb.engine
        plan = pb.plans.get(eng.cues[eng.index].cue_id) if eng.cues and hasattr(pb.plans, 'get') else None
        if plan is not None:
            adm = admit(plan, pb.status(), pb.profiles, pb.purpose)
            if adm.ok and (adm.profile.channels != self.granted.channels or plan.rate != self.granted.rate):
                return GoResult(False, 'refused before audio: STREAM_MISMATCH', adm)
            if adm.ok:
                worst = self.worst_case_dbfs(plan, adm.route)
                if worst is not None and worst > self.ceiling_dbfs + 1e-9:
                    return GoResult(False, f'refused before audio: LEVEL_CEILING ({worst:.1f} dBFS worst case, ceiling {self.ceiling_dbfs} dBFS)', adm)
        if not eng.termination_unconfirmed and eng.state.name == 'READY' and not self.device.prepare():
            return GoResult(False, 'refused before audio: OUTPUT_NOT_READY')
        res = pb.go()
        if res.started:
            self._rendered, self.stats, self._gen, self._deadline, self._peak = 0, PumpStats(), eng.generation, None, 0.0
            self.stop_record, self._t0, self.timeline = None, None, {}
        return res

    def worst_case_dbfs(self, plan, route) -> float | None:
        """Conservative post-gain bound per output channel: the SUM of every layer's asset peak times its one effective gain, over the
        layers routed to that channel. Nothing is clipped or limited: a cue above the ceiling is refused."""
        data = getattr(self.pb, 'data', None)
        if not hasattr(data, 'get'):
            return None
        per: dict = {}
        buses = dict(route)
        for l in plan.cue.layers:
            d = data.get(l.asset_id)
            if d is None or l.bus not in buses:
                continue
            g = plan.effective_gain(l.layer_id)
            for side, ch in zip((d.left, d.right), buses[l.bus]):
                per[ch] = per.get(ch, 0.0) + max(map(abs, side)) * g
        peak = max(per.values(), default=0.0)
        return 20 * math.log10(peak) if peak > 0 else -math.inf

    # -- the pump ---------------------------------------------------------------------------------------------------------------
    @property
    def running(self) -> bool:
        """True while the instance is sounding OR the finished instance still awaits the end of its output."""
        s = self.pb.session
        return s is not None and (s.active or self.pb.awaiting_executor) and not self.output_failed

    @property
    def awaiting_end(self) -> bool:
        return self.pb.awaiting_executor and not self.output_failed

    def draining(self) -> bool:
        """True unless the device queue was READ as empty (an unknown depth is not empty)."""
        return self.queue_depth() != 0

    def pump(self, max_blocks: int = 1) -> int:
        """Render and write at most `max_blocks` blocks (bounded work per call); once the scheduler has finished it instead polls the
        end of the output. Returns the blocks written."""
        done = 0
        while done < max_blocks and self.running:
            s = self.pb.session
            if not s.active:
                self._poll_end()
                break
            if not self._one_block():
                break
            done += 1
        return done

    def _one_block(self) -> bool:
        pb, s, st = self.pb, self.pb.session, self.stats
        budget = self.block / self.params.rate
        c0, t0 = time.process_time(), time.perf_counter()
        a, b = self._rendered, self._rendered + self.block
        try:
            if s.now < b:
                pb.advance(b - s.now, collect=False)          # the ONE scheduler decides; events are recorded by the lifecycle
            chans = s.backend.render(a, b)
            self._rendered = b
            for ch, x in chans.items():                        # the experimental level ceiling, post gain: refused, never clipped
                pk = max(map(abs, x), default=0.0)
                if pk > self._peak:
                    self._peak = pk
                if pk > self.ceiling * (1 + 1e-9):
                    raise O.OutputError(f'level ceiling exceeded on channel {ch}: {20 * math.log10(pk):.1f} dBFS > {self.ceiling_dbfs} dBFS')
            data = pcm.interleave(chans, self.granted.channels, self.block, self.granted.fmt)
            depth = self.device.delay_frames()                 # an XRUN raises here: it is a failure, not a small queue
            if depth is not None and depth >= self.queue_blocks * self.block:
                self.device.wait_writable(budget)
            if self._t0 is None:
                self._t0 = time.monotonic()
            self.device.write(data)
            if self.stop_record is not None and 'release_block_written_s' not in self.stop_record:
                self.stop_record['release_block_written_s'] = time.monotonic() - self._t0
            if not s.active:                                   # the scheduler is exhausted: that block was the LAST one
                st.scheduler_exhausted = st.final_block_submitted = True
                self.timeline['final_submitted_frame'] = b
                self.device.start_drain()                      # the intentional end of the stream: a device drain, not an inferred empty queue
                st.drain_started = True
        except Exception as e:                                 # rendering, conversion and output errors alike reach ONE boundary
            self._device_failed(e)
            return False
        dt = time.perf_counter() - t0
        st.blocks += 1
        st.frames_rendered += self.block
        st.peak_dbfs = 20 * math.log10(self._peak) if self._peak > 0 else None
        st.cpu_s += time.process_time() - c0
        st.total_block_s += dt
        st.max_block_s = max(st.max_block_s, dt)
        if dt > budget:
            st.deadline_misses += 1
        return True

    # -- the end of the output --------------------------------------------------------------------------------------------------
    def _drain_limit(self) -> float:
        if self.drain_timeout_s is not None:
            return self.drain_timeout_s
        return DRAIN_MARGIN_S + (self.granted.buffer_frames / self.params.rate)

    def _poll_end(self) -> bool:
        """One bounded step of waiting for the finished instance's output to end. The end is acknowledged only when the DEVICE reported
        the drain finished AND the driver confirmed the stream stopped. An XRUN, a failed wait or query, a drain that never finishes, an
        unreadable state or a failed stop is an output failure (silence owed), never a completion."""
        st = self.stats
        st.scheduler_exhausted = True
        try:
            if self._deadline is None:
                self._deadline = time.monotonic() + self._drain_limit()
            if not st.drain_started:                           # (a path that reached the end without the last block, e.g. a late poll)
                self.device.start_drain()
                st.drain_started = True
            if self.device.drain_status():
                after = self.queue_depth()                     # a cross-check, not the evidence: the evidence is the device's drain report
                self.timeline['queue_after_drain'] = after if after is not None else 'unknown'
                if after:
                    raise O.OutputError(f'the device reported the drain finished but its queue still reads {after} frames')
                st.drained = True
                self.timeline['drain_finished_s'] = time.monotonic() - (self._t0 or time.monotonic())
                if self.device.drop():                         # driver-confirmed stop of the finished stream
                    st.stopped_confirmed = True
                    self.timeline['termination_confirmed_s'] = time.monotonic() - (self._t0 or time.monotonic())
                    return self.pb.acknowledge_completion(self._gen)
                raise O.OutputError('the stream could not be confirmed stopped after the drain finished')
            if time.monotonic() >= self._deadline:
                raise O.OutputError(f'the output did not drain in time (queue depth {self._depth_text()})')
            self.device.wait_writable(0.005)
        except Exception as e:                                 # every end-of-stream problem reaches the ONE failure boundary
            self._device_failed(e)
        return False

    def _depth_text(self) -> str:
        d = self.queue_depth()
        return 'unknown' if d is None else str(d)

    def finish(self, max_wait_s: float = 1.0) -> bool:
        """Wait (bounded) for the finished instance's output to end. True only when the end was acknowledged; on timeout the output is
        reported as failed (silence owed, or confirmed by a successful drop)."""
        if self.output_failed or self.pb.session is None:
            return False
        if self.pb.session.active:
            return False                                       # the scheduler has not finished: nothing to wait for
        end = time.monotonic() + max_wait_s
        self._deadline = min(self._deadline or end, end)
        while self.awaiting_end:
            self._poll_end()
            if time.monotonic() >= end and self.awaiting_end:
                self._device_failed(O.OutputError('the output did not end within the allowed wait'))
        return not self.pb.awaiting_executor and not self.output_failed

    # -- commands ---------------------------------------------------------------------------------------------------------------
    def stop(self):
        """STOP through the lifecycle. After the scheduler has finished (the output is only draining) STOP discards the queue and the end is
        acknowledged only if the device confirms the drop. A hard abort (a second STOP while stopping) drops the queue and is
        acknowledged only if the device reports it; otherwise it fails unconfirmed at its bound."""
        if self.output_failed:
            return None
        try:
            depth = self.device.delay_frames()
        except O.OutputError as e:                             # an XRUN (or lost device) found at STOP is a failure, never a clean STOP
            self._device_failed(e)
            return 'drop'
        self.stats.stop_queue_frames = depth
        s = self.pb.session
        rec = {'command_frame': s.now if s is not None else None, 'submitted_frames': self._rendered, 'queue_frames_at_stop': depth,
               'command_s': (time.monotonic() - self._t0) if self._t0 is not None else None}
        if self.stop_record is None:                           # the FIRST STOP is the measured one; a second is the abort
            self.stop_record = rec
        else:
            self.stop_record.setdefault('abort', rec)
        if self.pb.awaiting_executor:
            if self.device.drop():
                self.stats.stopped_confirmed = True
                self.pb.acknowledge_completion(self._gen)
            else:
                self._device_failed(O.OutputError('the queue could not be discarded on STOP'))
            return 'drop'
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
        was = self.running
        self.pb.audio_changed()
        if was and self.pb.engine.termination_unconfirmed:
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
        if isinstance(exc, O.Underrun):
            self.stats.underrun_seen = True
        self.output_failed = True
        self.pb.report_failure(f'output failure: {type(exc).__name__}')
        self.confirm_silence()

    def confirm_silence(self) -> bool:
        """Ask the device to discard its queue. Only a device that REPORTS it did so can confirm; the lifecycle then decides whether
        an acknowledgement is owed (a stale, duplicate or unowed one changes nothing). Called once per failure; further attempts are
        explicit operator calls, never an automatic retry loop. CAVEAT: after a lost device the confirmation comes from whatever device is
        now open; this tool cannot prove it is the same hardware, so the operator attests the identity (discovery `compare`) before
        calling it."""
        if not self.pb.engine.termination_unconfirmed:
            return False
        if not self.device.drop():
            return False
        return self.pb.late_silence_ack()

    def shutdown(self) -> dict:
        """Cleanup for an exception or Ctrl-C: request termination, record the acknowledgement actually obtained, close the stream.
        Never raises."""
        out = {'was_running': False, 'termination_requested': False, 'silence_confirmed': None, 'closed': False}
        try:
            if self.running:
                out['was_running'] = True
                if self.pb.awaiting_executor:
                    self._device_failed(O.OutputError('interrupted while the output was ending'))
                else:
                    self.output_failed = True
                    self.pb.report_failure('output failure: interrupted')
                    self.confirm_silence()
                out['termination_requested'] = True
            elif self.granted is not None:
                self.device.drop()
            out['silence_confirmed'] = self.silence_confirmed
        except Exception as e:                                  # noqa: BLE001 - cleanup must not raise
            out['cleanup_error'] = f'{type(e).__name__}: {e}'
        try:
            self.close()
            out['closed'] = True
        except Exception as e:                                  # noqa: BLE001
            out['close_error'] = f'{type(e).__name__}: {e}'
        return out

    @property
    def silence_confirmed(self) -> bool:
        return self.pb.silence_confirmed

    def stop_timeline(self) -> dict | None:
        """The STOP of this instance, on the scheduler / stream timeline (investigation I05), as FACTS of three kinds kept apart:
          * scheduler facts (cue frames, from the lifecycle's own event log): the frame at which STOP arrived and release began, the frame
            at which the last layer finished releasing, the last frame submitted;
          * software facts (this host's monotonic clock): when STOP was called and when the first block carrying the release was written;
          * device facts (as the driver reports them): the queue depth at STOP, when the drain finished, when the stop was confirmed.
        `predicted_stop_to_silence_frames` is a MODEL (queued frames plus the authored release), not a measurement; the measurement is
        `release-analyse` on a loopback or external capture. None when no STOP happened."""
        rec = self.stop_record
        if rec is None:
            return None
        log = self.pb.log
        begins = [e.frame for e in log if e.kind == 'release_begin']
        ends = [e.frame for e in log if e.kind in ('layer_released', 'layer_silenced', 'layer_cancelled')]
        qs = rec.get('queue_frames_at_stop')
        release_frames = (max(ends) - min(begins)) if begins and ends else None
        out = {
            'scheduler': {'stop_command_cue_frame': rec['command_frame'], 'release_initiated_cue_frame': min(begins) if begins else None,
                          'release_end_cue_frame': max(ends) if ends else None, 'release_frames': release_frames,
                          'final_submitted_frame': self.timeline.get('final_submitted_frame'), 'submitted_frames_at_stop': rec['submitted_frames']},
            'software': {'stop_command_s': rec['command_s'], 'first_release_block_written_s': rec.get('release_block_written_s'),
                         'command_to_first_release_block_s': (None if rec.get('release_block_written_s') is None or rec['command_s'] is None
                                                              else rec['release_block_written_s'] - rec['command_s']),
                         'clock': 'monotonic seconds since the first block of this instance was written, on THIS host'},
            'device': {'queue_frames_at_stop': qs, 'drain_finished_s': self.timeline.get('drain_finished_s'),
                       'termination_confirmed_s': self.timeline.get('termination_confirmed_s'), 'played_out': self.end_facts()['played_out'],
                       'termination_confirmed': self.end_facts()['termination_confirmed']},
            'model': {'audible_position_at_stop_frames': None if qs is None else rec['submitted_frames'] - qs,
                      'predicted_stop_to_silence_frames': None if qs is None or release_frames is None else qs + release_frames,
                      'predicted_after_abort_frames': 0 if qs is not None else None,
                      'meaning': 'queued frames plus the authored release; excludes any converter or analogue delay beyond what the driver reports'},
        }
        if 'abort' in rec:
            out['abort'] = {'command_cue_frame': rec['abort']['command_frame'], 'queue_frames_at_abort': rec['abort']['queue_frames_at_stop']}
        return out

    def end_facts(self) -> dict:
        """The facts about the END of the output, kept apart. `played_out` is True only for a drain the device reported finished with no
        underrun, a stop the driver confirmed and an executor acknowledgement; a failure followed by a successful drop leaves
        `termination_confirmed` True and `played_out` False."""
        st, eng = self.stats, self.pb.engine
        return {'scheduler_exhausted': st.scheduler_exhausted, 'final_block_submitted': st.final_block_submitted, 'drain_started': st.drain_started,
                'drained_by_device': st.drained, 'underrun_seen': st.underrun_seen, 'device_underruns_counted': self.device.diagnostics().get('underruns'),
                'stop_confirmed_by_driver': st.stopped_confirmed, 'output_failed': self.output_failed,
                'termination_confirmed': bool(self.pb.silence_confirmed) and not eng.termination_unconfirmed,
                'played_out': bool(st.drained and not st.underrun_seen and st.stopped_confirmed and not self.output_failed and not self.pb.awaiting_executor)}

    def diagnostics(self) -> dict:
        return {'end': self.end_facts(), 'stop_record': self.stop_record, 'timeline': dict(self.timeline), 'pump': self.stats.as_dict(), 'device': self.device.diagnostics(), 'block_frames': self.block,
                'queue_blocks': self.queue_blocks, 'granted': None if self.granted is None else self.granted.__dict__,
                'level_ceiling_dbfs': self.ceiling_dbfs, 'awaiting_end': self.pb.awaiting_executor,
                'layer_isolation_supported': LAYER_ISOLATION_SUPPORTED, 'silence_confirmed': self.silence_confirmed}
