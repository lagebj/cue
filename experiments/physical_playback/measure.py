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
        if not (1 <= ch <= MAX_CAPTURE_CHANNELS and rate > 0 and total / rate <= MAX_CAPTURE_S):
            raise MeasurementRefused(f'capture of {ch} channels, {total / max(rate, 1):.0f} s is outside the experimental bounds '
                                     f'({MAX_CAPTURE_CHANNELS} channels, {MAX_CAPTURE_S} s)')
        det = StreamingOnsets(ch, threshold, max(1, int(min_gap_s * rate)))
        left, read = total, 0
        while left > 0:
            raw = w.readframes(min(chunk_frames, left))
            n = len(raw) // (width * ch)
            if n == 0:
                break
            left -= n
            read += n
            det.feed(_decode(raw, width, ch))
    det.header_frames, det.channels_in_capture = total, ch
    return rate, read, det            # frames actually READ: a file shorter than its header says is a truncated capture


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


class MeasurementRefused(ValueError):
    """The expectation and the capture cannot be compared at all (different rate, layout or class). Content problems (missing or extra
    markers, a truncated capture) are NOT raised: they are reported as an inconclusive result."""


MIN_CHANNELS = 2          # relative alignment between buses cannot be expressed with fewer
MIN_MARKERS = 2           # a drift cannot be expressed with fewer; these are what the measurement needs to say anything, not acceptance values
MAX_MARKERS = 2_000_000   # experimental bound on the size of one expectation (all channels together)
MAX_CAPTURE_S = 7200      # experimental bound on one analysed capture (the required 60-minute run fits twice)
MAX_CAPTURE_CHANNELS = 32


def analyse(channels: list, rate: int, block_frames: int, expected: dict, evidence_class: str, threshold: float = 0.01,
            min_gap_s: float = 0.05, **kw) -> dict:
    """`channels`: list of per-channel sample lists. `expected`: {1-based channel: [expected onset frames]} (the marker pulses the
    test cue contains, from authored arithmetic). See `analyse_onsets` for the verdict and its keyword arguments."""
    gap = max(1, int(min_gap_s * rate))
    kw.setdefault('capture_frames', len(channels[0]) if channels else 0)
    return analyse_onsets([onsets(c, threshold, gap) for c in channels], rate, block_frames, expected, evidence_class, **kw)


def analyse_onsets(found_by_channel: list, rate: int, block_frames: int, expected: dict, evidence_class: str, *, offset_frames=None,
                   capture_frames=None, expected_frames=None, expected_rate=None, stream_channels=None, capture_channels=None) -> dict:
    """Onsets already detected (`StreamingOnsets.found` or `onsets`) against the authored expectation.

    Frame zero of a capture is NOT frame zero of the cue: a recording starts before playback and the path has its own latency.
    `offset_frames` is the capture frame at which the cue's frame 0 is expected, INCLUDING the calibrated path latency (the operator
    states it; 0 for a digital buffer). When it is None, the common offset is ESTIMATED from the first marker of the channels (the
    median) and the absolute deviation is reported as NOT assessed: an offset estimated from the data it judges proves nothing.

    Three separate tests, each against the I04 tolerance (within one block, at most 1 ms; no replacement threshold is invented):
      * relative alignment: at EVERY marker the channels must agree with each other (max - min of the deviations);
      * stability: every marker must stay within the tolerance of the channel's own first marker (accumulating drift);
      * absolute: only when the offset was stated, the deviation from the authored time.
    The verdict also needs: at least MIN_CHANNELS channels, MIN_MARKERS markers per channel, exactly the expected number of markers on
    every channel (missing or extra is inconclusive), and a capture that covers the intended span (a truncated one is inconclusive).
    Raises MeasurementRefused when the expectation and the capture cannot be compared (rate, layout, class)."""
    if evidence_class not in EVIDENCE_CLASSES:
        raise MeasurementRefused(f'evidence_class must be one of {EVIDENCE_CLASSES}')
    if not (isinstance(rate, int) and rate > 0 and isinstance(block_frames, int) and block_frames > 0):
        raise MeasurementRefused('rate and block size must be positive integers')
    if expected_rate is not None and expected_rate != rate:
        raise MeasurementRefused(f'the expectation was authored for {expected_rate} Hz, the capture is {rate} Hz: not comparable')
    if stream_channels is not None and capture_channels is not None and stream_channels != capture_channels:
        raise MeasurementRefused(f'the expectation is for a {stream_channels}-channel stream, the capture has {capture_channels} channels: not comparable')
    if len(found_by_channel) > MAX_CAPTURE_CHANNELS or sum(len(v) for v in expected.values()) > MAX_MARKERS:
        raise MeasurementRefused('capture or expectation exceeds the experimental bounds')
    tol = tolerance_frames(rate, block_frames)
    problems, report = [], {}
    if len(expected) < MIN_CHANNELS:
        problems.append(f'{len(expected)} expected channel(s): at least {MIN_CHANNELS} are needed to express relative alignment')
    start = offset_frames if offset_frames is not None else (0 if evidence_class == 'digital' else None)
    est = start is None
    if capture_frames is not None and expected_frames is not None and capture_frames < (start or 0) + expected_frames:
        problems.append(f'capture truncated: {capture_frames} frames captured, {(start or 0) + expected_frames} needed for the intended span')
    raw = {}
    for ch, exp in sorted(expected.items()):
        if not (1 <= ch <= len(found_by_channel)):
            report[ch] = {'conclusive': False, 'reason': 'channel not in the capture'}
        elif len(exp) < MIN_MARKERS:
            report[ch] = {'conclusive': False, 'reason': f'{len(exp)} expected marker(s): at least {MIN_MARKERS} are needed'}
        elif len(found_by_channel[ch - 1]) != len(exp):
            report[ch] = {'conclusive': False, 'reason': f'{len(found_by_channel[ch - 1])} onsets found, {len(exp)} expected',
                          'onsets': list(found_by_channel[ch - 1])}
        else:
            raw[ch] = [f - e for f, e in zip(found_by_channel[ch - 1], exp)]
    if est and raw:
        firsts = sorted(d[0] for d in raw.values())
        start = firsts[len(firsts) // 2] if len(firsts) % 2 else (firsts[len(firsts) // 2 - 1] + firsts[len(firsts) // 2]) // 2
    dev = {ch: [x - (start or 0) for x in d] for ch, d in raw.items()}
    for ch, d in dev.items():
        exp = expected[ch]
        slope = _slope(exp, d)
        stab = max(abs(x - d[0]) for x in d)
        report[ch] = {'conclusive': True, 'onsets': found_by_channel[ch - 1], 'deviation_frames': d,
                      'max_abs_deviation_frames': max(map(abs, d)), 'drift_frames_per_s': slope * rate, 'drift_ppm': slope * 1e6,
                      'max_excursion_from_first_marker_frames': stab, 'stable': stab <= tol,
                      'within_tolerance': None if est else max(map(abs, d)) <= tol}
    channels_ok = bool(dev) and len(dev) == len(expected)
    spread = [max(v) - min(v) for v in zip(*dev.values())] if len(dev) >= 2 else []
    relative_ok = bool(spread) and max(spread) <= tol
    ref = min(dev) if dev else None
    rel_drift = {ch: _slope(expected[ref], [x - y for x, y in zip(d, dev[ref])]) * 1e6 for ch, d in dev.items() if ch != ref} if ref else {}
    stable_ok = channels_ok and all(r['stable'] for r in report.values() if r.get('conclusive'))
    absolute = None if est else (channels_ok and all(r['within_tolerance'] for r in report.values() if r.get('conclusive')))
    verdict = channels_ok and not problems and relative_ok and stable_ok and absolute is not False
    firsts = {ch: d[0] for ch, d in dev.items()}
    rel = {ch: v - min(firsts.values()) for ch, v in firsts.items()} if firsts else {}
    return {'evidence_class': evidence_class, 'tolerance_frames': tol, 'rate': rate, 'block_frames': block_frames, 'channels': report,
            'problems': problems, 'cue_start_in_capture_frames': start, 'cue_start_stated': not est,
            'common_offset_estimated_from_data': est, 'absolute_assessed': not est,
            'relative_ok': relative_ok, 'max_relative_divergence_frames': max(spread, default=None),
            'relative_drift_ppm_vs_reference': rel_drift, 'reference_channel': ref, 'stable_ok': stable_ok, 'absolute_ok': absolute,
            'relative_start_frames': rel, 'relative_start_ms': {ch: v * 1000.0 / rate for ch, v in rel.items()},
            'capture_frames': capture_frames, 'expected_frames': expected_frames,
            'all_conclusive_and_within_tolerance': verdict,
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
