"""Alignment, offset and drift measurement (investigation I04), for a DIGITAL buffer or a LOOPBACK / EXTERNAL capture alike.

The function does not know which one it was given: the caller labels the evidence (`evidence_class`), and a digital result is never
reported as physical. A correctly aligned generated buffer proves the scheduler and the renderer, not the interface, the cable, the
converters or the analogue path.

Onsets are found by threshold on the absolute sample value (sample-accurate; no interpolation is claimed). Tolerance is the
investigation target of I04, not a new threshold: within one block and no more than 1 ms.
"""
import wave
from array import array

EVIDENCE_CLASSES = ('digital', 'loopback', 'external')


def tolerance_frames(rate: int, block_frames: int) -> int:
    """'Within one block, no more than 1 ms' (docs/INVESTIGATIONS.md I04): the smaller of the two, at least one frame."""
    return max(1, min(block_frames, rate // 1000))


def onsets(samples, threshold: float, min_gap_frames: int) -> list:
    """Frames at which the signal rises through `threshold` after at least `min_gap_frames` frames below it (a burst's own zero
    crossings are therefore one onset, not many)."""
    out, last_hit = [], None
    for i, x in enumerate(samples):
        if abs(x) >= threshold:
            if last_hit is None or i - last_hit >= min_gap_frames:
                out.append(i)
            last_hit = i
    return out


class StreamingOnsets:
    """Onset detection over blocks of any size with bounded memory: only the onsets themselves are kept (a pulse train of 10 per second
    for an hour is 36 000 integers per channel), never the samples. Equivalent to `onsets` on the concatenated signal, whatever the block
    boundaries are. A coarse per-sub-block maximum skips silence at C speed, so an hour-long capture analyses in bounded time."""
    SUB = 256

    def __init__(self, n_channels: int, threshold: float, min_gap_frames: int):
        self.threshold, self.gap, self.pos = threshold, min_gap_frames, 0
        self.last = [None] * n_channels
        self.found = [[] for _ in range(n_channels)]

    def feed(self, chans: list) -> None:
        n = len(chans[0]) if chans else 0
        for c, x in enumerate(chans):
            last, found, thr, gap = self.last[c], self.found[c], self.threshold, self.gap
            for a in range(0, n, self.SUB):
                sub = x[a:a + self.SUB]
                if max(map(abs, sub)) < thr:
                    continue
                for i, v in enumerate(sub, self.pos + a):
                    if abs(v) >= thr:
                        if last is None or i - last >= gap:
                            found.append(i)
                        last = i
            self.last[c] = last
        self.pos += n


def stream_wav(path: str, threshold: float = 0.01, min_gap_s: float = 0.05, chunk_frames: int = 48000):
    """(rate, frames, StreamingOnsets) of a PCM WAV capture read in bounded chunks (16, 24 or 32-bit)."""
    with wave.open(path, 'rb') as w:
        ch, width, rate, total = w.getnchannels(), w.getsampwidth(), w.getframerate(), w.getnframes()
        det = StreamingOnsets(ch, threshold, max(1, int(min_gap_s * rate)))
        left = total
        while left > 0:
            raw = w.readframes(min(chunk_frames, left))
            n = len(raw) // (width * ch)
            if n == 0:
                break
            left -= n
            det.feed(_decode(raw, width, ch))
    return rate, total, det


def _decode(raw: bytes, width: int, ch: int) -> list:
    if width == 2:
        a, full = array('h'), 32768.0
        a.frombytes(raw)
    elif width == 4:
        a, full = array('i'), 2147483648.0
        a.frombytes(raw)
    elif width == 3:
        a, full = [int.from_bytes(raw[i:i + 3], 'little', signed=True) for i in range(0, len(raw), 3)], 8388608.0
    else:
        raise ValueError(f'unsupported sample width {width}')
    return [[x / full for x in a[c::ch]] for c in range(ch)]


def read_wav(path: str) -> tuple:
    """(rate, [one list of linear samples per channel]) of a PCM WAV capture (16, 24 or 32-bit). Raises ValueError otherwise."""
    with wave.open(path, 'rb') as w:
        n, ch, width, rate = w.getnframes(), w.getnchannels(), w.getsampwidth(), w.getframerate()
        if n > 48000 * 4000:
            raise ValueError('capture longer than the experimental bound of 4000 s at 48 kHz')
        raw = w.readframes(n)
    return rate, _decode(raw, width, ch)


def analyse(channels: list, rate: int, block_frames: int, expected: dict, evidence_class: str, threshold: float = 0.01,
            min_gap_s: float = 0.05) -> dict:
    """`channels`: list of per-channel sample lists. `expected`: {1-based channel: [expected onset frames]} (the marker pulses the
    test cue contains, from the scheduler's plan). Reports, per channel: onsets found, deviation of each from the expectation,
    maximum absolute deviation, the linear drift (frames per second and ppm) and whether everything is inside the I04 tolerance.
    Missing or extra onsets make the channel NOT conclusive; they are never ignored."""
    gap = max(1, int(min_gap_s * rate))
    return analyse_onsets([onsets(c, threshold, gap) for c in channels], rate, block_frames, expected, evidence_class)


def analyse_onsets(found_by_channel: list, rate: int, block_frames: int, expected: dict, evidence_class: str) -> dict:
    """The same analysis from already detected onsets (`StreamingOnsets.found` or `onsets`)."""
    if evidence_class not in EVIDENCE_CLASSES:
        raise ValueError(f'evidence_class must be one of {EVIDENCE_CLASSES}')
    tol = tolerance_frames(rate, block_frames)
    report, all_ok = {}, True
    for ch, exp in sorted(expected.items()):
        if not (1 <= ch <= len(found_by_channel)):
            report[ch] = {'conclusive': False, 'reason': 'channel not in the capture'}
            all_ok = False
            continue
        found = found_by_channel[ch - 1]
        if len(found) != len(exp):
            report[ch] = {'conclusive': False, 'reason': f'{len(found)} onsets found, {len(exp)} expected', 'onsets': found}
            all_ok = False
            continue
        dev = [f - e for f, e in zip(found, exp)]
        slope = _slope(exp, dev)
        within = max(abs(d) for d in dev) <= tol if dev else True
        report[ch] = {'conclusive': True, 'onsets': found, 'deviation_frames': dev, 'max_abs_deviation_frames': max(map(abs, dev), default=0),
                      'drift_frames_per_s': slope * rate, 'drift_ppm': slope * 1e6, 'within_tolerance': within}
        all_ok &= within
    # relative alignment between channels: first expected onset of each against the earliest channel, in frames and ms
    firsts = {ch: r['onsets'][0] - expected[ch][0] for ch, r in report.items() if r.get('conclusive') and expected[ch]}
    rel = {ch: v - min(firsts.values()) for ch, v in firsts.items()} if firsts else {}
    return {'evidence_class': evidence_class, 'tolerance_frames': tol, 'rate': rate, 'block_frames': block_frames, 'channels': report,
            'relative_start_frames': rel, 'relative_start_ms': {ch: v * 1000.0 / rate for ch, v in rel.items()},
            'all_conclusive_and_within_tolerance': all_ok and bool(report),
            'meaning': {'digital': 'scheduler and renderer only; says nothing about the interface or the analogue path',
                        'loopback': 'the interface and its converters are included; the loopback path adds its own latency, which must be calibrated out',
                        'external': 'an independent instrument; the strongest class'}[evidence_class]}


def _slope(xs, ys) -> float:
    """Least-squares slope of deviation against expected frame (frames of deviation per frame of time)."""
    n = len(xs)
    if n < 2:
        return 0.0
    mx, my = sum(xs) / n, sum(ys) / n
    den = sum((x - mx) ** 2 for x in xs)
    return 0.0 if den == 0 else sum((x - mx) * (y - my) for x, y in zip(xs, ys)) / den
