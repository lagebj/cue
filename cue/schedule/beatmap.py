"""Logical time map: musical position <-> sample frame, in exact integer arithmetic (V5T, docs/MUSICAL-TIMING.md).

A musical position is an integer number of TICKS (`TICKS_PER_BEAT` = 960 per beat, so halves, thirds, quarters, fifths and
sixteenths of a beat are exact). A tempo is an integer number of milli-beats per minute (the unit of the timing documents).
A `BeatMap` is piecewise constant tempo: each segment pins one (tick, frame) point and a tempo, and

    frame_of(tick) = seg.frame + floor((tick - seg.tick) * rate * 60000 / (seg.mbpm * 960))

Every frame is computed from the segment's pinned point by ONE floor division, never by summing rounded per-beat or per-seam
intervals, so a loop seam at tick `start + intro + k * loop` has the same rounding error for k = 1 and k = 10**9: it cannot
accumulate drift (tests/test_schedule_timemap.py). Non-integral seam positions are therefore exact in the musical domain and
are rounded exactly once, towards the earlier frame, at the point they are placed on the sample timeline.

The map is IMMUTABLE. `revise` returns a new map whose earlier part is unchanged, so a position that is already in the past never
moves: a revision can only change where FUTURE positions fall, and never to a frame before the revision frame. This is what keeps
"no retroactive events" a property of the arithmetic rather than a policy of the caller.

This is NOT a time stretcher. It states where a musical position falls on the sample timeline; it changes no audio, selects no
algorithm and says nothing about how a source would be rendered at that rate (V6T4a/V6T4b).
"""
from dataclasses import dataclass

TICKS_PER_BEAT = 960
MBPM_PER_BPM = 1000
MAX_SEGMENTS = 16          # bounded history: segments entirely in the past are dropped, oldest first
TEMPO_BOUNDS = (20_000, 400_000)   # the representable range of the timing documents (cue.domain.timing.TEMPO_MBPM), not a qualified range


def _int(v) -> bool:
    return isinstance(v, int) and not isinstance(v, bool)


@dataclass(frozen=True)
class Segment:
    tick: int
    frame: int
    mbpm: int


@dataclass(frozen=True)
class BeatMap:
    rate: int
    segments: tuple          # ascending by tick AND by frame; never empty

    def __post_init__(self):
        if not _int(self.rate) or self.rate <= 0 or not self.segments or len(self.segments) > MAX_SEGMENTS:
            raise ValueError('a beat map needs a positive integer rate and 1 to %d segments' % MAX_SEGMENTS)
        prev = None
        for s in self.segments:
            if not (_int(s.tick) and _int(s.frame) and _int(s.mbpm)) or not TEMPO_BOUNDS[0] <= s.mbpm <= TEMPO_BOUNDS[1]:
                raise ValueError('segment values must be integers with a representable tempo')
            if prev is not None and not (s.tick > prev.tick and s.frame > prev.frame):
                raise ValueError('segments must strictly ascend in tick and frame')
            prev = s

    @staticmethod
    def anchored(rate: int, tick: int, frame: int, mbpm: int) -> 'BeatMap':
        return BeatMap(rate, (Segment(tick, frame, mbpm),))

    @property
    def mbpm(self) -> int:
        """The tempo of the LAST segment: the tempo in force from the latest revision onward."""
        return self.segments[-1].mbpm

    def _seg_for_tick(self, tick: int) -> Segment:
        seg = self.segments[0]
        for s in self.segments:
            if s.tick <= tick:
                seg = s
        return seg

    def _seg_for_frame(self, frame: int) -> Segment:
        seg = self.segments[0]
        for s in self.segments:
            if s.frame <= frame:
                seg = s
        return seg

    def frame_of(self, tick: int) -> int:
        """The sample frame of a musical position: exact, one floor division from the pinned point of its segment."""
        s = self._seg_for_tick(tick)
        return s.frame + ((tick - s.tick) * self.rate * 60_000) // (s.mbpm * TICKS_PER_BEAT)

    def tick_at(self, frame: int) -> int:
        """The musical position at or just before a frame (floor)."""
        s = self._seg_for_frame(frame)
        return s.tick + ((frame - s.frame) * s.mbpm * TICKS_PER_BEAT) // (self.rate * 60_000)

    def revise(self, at_frame: int, mbpm: int, shift_frames: int = 0) -> 'BeatMap':
        """A new map that agrees with this one for every position whose frame is at or before `at_frame`, and from the next tick on
        runs at `mbpm`, its pinned frame moved by `shift_frames` (a bounded phase correction the CALLER has already limited).
        The new segment never begins before `at_frame + 1`: nothing is ever moved into the past."""
        segs = list(self.segments)
        while len(segs) > 1 and segs[-1].frame > at_frame:       # a segment pinned in the future has not taken effect: it is superseded
            segs.pop()
        if segs[0].frame > at_frame:
            raise ValueError('a revision cannot precede the first pinned frame')
        base = BeatMap(self.rate, tuple(segs))
        t = base.tick_at(at_frame) + 1
        segs.append(Segment(t, max(base.frame_of(t) + shift_frames, at_frame + 1), mbpm))
        while len(segs) > MAX_SEGMENTS:                           # bounded memory: the oldest (past) segments go first
            segs.pop(0)
        segs = tuple(segs)
        return BeatMap(self.rate, segs)


def frames_per_beat_floor(rate: int, mbpm: int) -> int:
    return rate * 60_000 // mbpm


@dataclass(frozen=True)
class LayerMap:
    """The per-layer logical time map of an ADAPTIVE layer: where its structural boundaries fall on the sample timeline, derived from
    a shared (or tempo-derived) `BeatMap` and the layer's authored musical geometry. A free-running layer has none (identity: the
    original sample-frame timeline). Boundary k lies at tick `start_tick + intro_ticks + k * loop_ticks`: k = 0 is the end of an
    intro, k >= 1 the k-th loop seam; each is rounded ONCE, from the exact tick (no drift, however far k grows). `repeat` is the
    number of loop plays (None = until stop; a one-shot has `looping=False`, `repeat=1`). This is a statement of WHEN, never of how
    audio is stretched: it contains no signal processing."""
    beat_map: BeatMap
    start_tick: int
    intro_ticks: int
    loop_ticks: int
    repeat: int | None
    looping: bool

    def first_boundary(self) -> int:
        return 0 if self.intro_ticks else 1

    def has_boundary(self, k: int) -> bool:
        return self.looping and k >= self.first_boundary() and (self.repeat is None or k < self.repeat)

    def boundary_frame(self, k: int) -> int:
        return self.beat_map.frame_of(self.start_tick + self.intro_ticks + k * self.loop_ticks)

    def end_frame(self) -> int | None:
        return None if self.repeat is None else self.beat_map.frame_of(self.start_tick + self.intro_ticks + self.repeat * self.loop_ticks)

    def with_map(self, beat_map: BeatMap) -> 'LayerMap':
        return LayerMap(beat_map, self.start_tick, self.intro_ticks, self.loop_ticks, self.repeat, self.looping)

    def source_offset(self, frame: int, source_mbpm: int) -> int:
        """Logical source position (in frames of the original stem) that corresponds to a playback frame under this map: the
        diagnostic a later time stretcher (V6T4a/b) must honour. It is arithmetic, not rendering."""
        ticks = self.beat_map.tick_at(frame) - self.start_tick
        return (ticks * self.beat_map.rate * 60_000) // (source_mbpm * TICKS_PER_BEAT)
