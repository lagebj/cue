"""I33 PROTOTYPE (test-only; never imported by cue/): can the production scheduler host musically relative starts?

A `Trace` is a deterministic synthetic tempo map (beat -> sample frame), NOT an estimator. A `BeatDriver` re-resolves the
still-pending, beat-anchored layer starts of a production `CueScheduler` through its public `retime_pending_start` seam when
the trace is revised. Nothing here estimates tempo, tracks phase or stretches audio, and nothing is advertised as implemented."""
from cue.schedule.scheduler import CueScheduler


class Trace:
    """segments: ((from_beat, period_frames), ...) ascending; beat 0 is frame 0. Pure integer arithmetic."""

    def __init__(self, segments):
        self.segments = tuple(segments)

    def period(self, beat: int) -> int:
        p = self.segments[0][1]
        for b, per in self.segments:
            if beat >= b:
                p = per
        return p

    def beat_frame(self, beat: int) -> int:
        return sum(self.period(k) for k in range(beat))


STEADY = Trace(((0, 24000),))                          # 120 BPM at 48 kHz
SPEEDING = Trace(((0, 24000), (2, 22000), (4, 20000)))
LOST = None                                            # no estimate: the authored fallback applies


class BeatDriver:
    def __init__(self, plan, anchors: dict, fallback_offsets: dict, trace=STEADY):
        """anchors: layer_id -> beat; fallback_offsets: layer_id -> authored frame used when the reference is lost."""
        self.sched, self.anchors, self.fallback = CueScheduler(plan), dict(anchors), dict(fallback_offsets)
        self.resolved: dict = {}
        self.update(trace)

    def update(self, trace) -> None:
        """Re-resolve every pending anchored layer under the (revised) trace; started layers are never touched."""
        for lid, beat in self.anchors.items():
            if self.sched.layer_state(lid) != 'pending':
                continue
            frame = self.fallback[lid] if trace is LOST else trace.beat_frame(beat)
            if self.resolved.get(lid) != frame:
                self.sched.retime_pending_start(lid, frame)
                self.resolved[lid] = frame

    def run(self, until, revisions=()):
        """Drive to `until`, applying trace revisions ((frame, trace), ...) at their frames."""
        out = []
        for frame, trace in sorted(revisions, key=lambda r: r[0]):
            out += self.sched.run_until(frame)
            self.update(trace)
        out += self.sched.run_until(until)
        return out
