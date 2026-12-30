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

    def __init__(self, n_channels: int, threshold: float, min_gap_frames: int, max_onsets: int | None = None):
        self.threshold, self.gap, self.pos = threshold, min_gap_frames, 0
        self.last = [None] * n_channels
        self.found = [[] for _ in range(n_channels)]
        self.max_onsets, self.count = max_onsets, 0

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
                            self.count += 1
                            if self.max_onsets is not None and self.count > self.max_onsets:
                                raise MeasurementRefused(f'more than {self.max_onsets} onsets: the threshold is probably inside the noise floor of the capture')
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
        det = StreamingOnsets(ch, threshold, max(1, int(min_gap_s * rate)), MAX_MARKERS)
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
    """The expectation and the capture cannot be compared at all (invalid specification, different rate or layout, an impossible offset
    or channel map). Content problems (missing or extra markers, a truncated capture) are NOT raised: they are reported as an
    inconclusive result."""


MIN_CHANNELS = 2          # relative alignment between buses cannot be expressed with fewer
MIN_MARKERS = 2           # a drift cannot be expressed with fewer; these are what the measurement needs to say anything, not acceptance values
MAX_MARKERS = 2_000_000   # experimental bound on the size of one expectation (all channels together)
MAX_CAPTURE_S = 7200      # experimental bound on one analysed capture (the required 60-minute run fits twice)
MAX_CAPTURE_CHANNELS = 32
MAX_UNPAIRED_LISTED = 16  # how many unpaired markers a report lists (the count is always exact)
EXPECTED_SCHEMA = 'cue-v6-expected/2'
MIN_BLOCK, MAX_BLOCK = 16, 8192
MIN_RATE, MAX_RATE = 8000, 192000


def _is_int(v) -> bool:
    return isinstance(v, int) and not isinstance(v, bool)


def validate_expected(spec) -> dict:
    """The expected-onset specification `analyse` consumes, validated completely. Returns {'rate', 'frames', 'stream_channels',
    'block_frames', 'expected': {channel: [frames]}} or raises `MeasurementRefused` listing EVERY problem: an unrecognised schema, a
    missing or invalid rate, duration, layout or block size, channel identities outside the layout or duplicated, markers that are not
    strictly increasing non-negative integers inside the intended span, or more markers than the experimental bound."""
    if not isinstance(spec, dict):
        raise MeasurementRefused('the expectation is not a JSON object')
    why = []
    if spec.get('schema') != EXPECTED_SCHEMA:
        why.append(f'unrecognised schema {spec.get("schema")!r} (expected {EXPECTED_SCHEMA})')
    rate, frames, sc, block = spec.get('rate'), spec.get('frames'), spec.get('stream_channels'), spec.get('block_frames')
    if not (_is_int(rate) and MIN_RATE <= rate <= MAX_RATE):
        why.append(f'rate {rate!r} is missing or outside {MIN_RATE}..{MAX_RATE}')
    if not (_is_int(frames) and frames > 0 and (not _is_int(rate) or frames <= MAX_CAPTURE_S * rate)):
        why.append(f'frames (the intended duration) {frames!r} is missing, not positive, or longer than {MAX_CAPTURE_S} s')
    if not (_is_int(sc) and MIN_CHANNELS <= sc <= MAX_CAPTURE_CHANNELS):
        why.append(f'stream_channels {sc!r} is missing or outside {MIN_CHANNELS}..{MAX_CAPTURE_CHANNELS}')
    if not (_is_int(block) and MIN_BLOCK <= block <= MAX_BLOCK):
        why.append(f'block_frames {block!r} is missing or outside {MIN_BLOCK}..{MAX_BLOCK}')
    raw = spec.get('expected')
    exp: dict = {}
    if not isinstance(raw, dict) or not raw:
        why.append('expected (the markers per channel) is missing or empty')
    else:
        total = 0
        for k, v in raw.items():
            try:
                ch = int(k)
            except (TypeError, ValueError):
                why.append(f'channel identity {k!r} is not a number')
                continue
            if str(ch) != k or (_is_int(sc) and not 1 <= ch <= sc) or ch < 1:
                why.append(f'channel identity {k!r} is not a canonical channel number inside the {sc!r}-channel layout')
            elif ch in exp:
                why.append(f'channel {ch} is listed twice')
            elif not (isinstance(v, list) and all(_is_int(x) and x >= 0 for x in v)):
                why.append(f'channel {ch}: markers must be a list of non-negative integers')
            elif any(b <= a for a, b in zip(v, v[1:])):
                why.append(f'channel {ch}: marker positions are not strictly increasing')
            elif _is_int(frames) and v and v[-1] >= frames:
                why.append(f'channel {ch}: a marker at {v[-1]} lies outside the intended span of {frames} frames')
            else:
                exp[ch] = v
                total += len(v)
        if total > MAX_MARKERS:
            why.append(f'{total} markers exceed the experimental bound of {MAX_MARKERS}')
    if why:
        raise MeasurementRefused('invalid expectation:\n  - ' + '\n  - '.join(why))
    return {'rate': rate, 'frames': frames, 'stream_channels': sc, 'block_frames': block, 'expected': exp}


def parse_channel_map(text: str, expected_channels, capture_channels: int) -> dict:
    """`--capture-channel-map 1:1,2:2,...` -> {expected channel: capture channel}. Must be ONE-TO-ONE and complete: every expected channel
    mapped exactly once, no capture channel used twice, every capture channel inside the file; nothing is silently overwritten."""
    pairs, why = [], []
    for tok in str(text).split(','):
        a, _, b = tok.strip().partition(':')
        if not (a.isdigit() and b.isdigit()):
            why.append(f'{tok.strip()!r} is not <expected channel>:<capture channel>')
        else:
            pairs.append((int(a), int(b)))
    if why:
        raise MeasurementRefused('invalid --capture-channel-map: ' + '; '.join(why))
    keys, vals = [a for a, _ in pairs], [b for _, b in pairs]
    dup_k = sorted({k for k in keys if keys.count(k) > 1})
    dup_v = sorted({v for v in vals if vals.count(v) > 1})
    if dup_k:
        why.append(f'expected channel(s) {dup_k} are assigned more than once')
    if dup_v:
        why.append(f'capture channel(s) {dup_v} are used by more than one expected channel (not one-to-one)')
    if set(keys) != set(expected_channels):
        why.append(f'the map covers channels {sorted(set(keys))}, the expectation has {sorted(expected_channels)}')
    if not all(1 <= v <= capture_channels for v in vals):
        why.append(f'a capture channel lies outside the {capture_channels}-channel capture')
    if why:
        raise MeasurementRefused('invalid --capture-channel-map: ' + '; '.join(why))
    return dict(pairs)


def analyse(channels: list, rate: int, block_frames: int, expected: dict, evidence_class: str, threshold: float = 0.01,
            min_gap_s: float = 0.05, **kw) -> dict:
    """`channels`: list of per-channel sample lists. `expected`: {1-based channel: [expected onset frames]} (the marker pulses the
    test cue contains, from authored arithmetic). See `analyse_onsets` for the verdict and its keyword arguments."""
    gap = max(1, int(min_gap_s * rate))
    kw.setdefault('capture_frames', len(channels[0]) if channels else 0)
    return analyse_onsets([onsets(c, threshold, gap) for c in channels], rate, block_frames, expected, evidence_class, **kw)


def _median_int(xs: list) -> int:
    xs = sorted(xs)
    n = len(xs)
    return xs[n // 2] if n % 2 else (xs[n // 2 - 1] + xs[n // 2]) // 2


def analyse_onsets(found_by_channel: list, rate: int, block_frames: int, expected: dict, evidence_class: str, *, offset_frames=None,
                   capture_frames=None, expected_frames=None, expected_rate=None, stream_channels=None, capture_channels=None) -> dict:
    """Onsets already detected (`StreamingOnsets.found` or `onsets`) against the authored expectation.

    ORIGIN. Frame zero of a capture is NOT frame zero of the cue: a recording starts before playback and the path has its own latency.
    `offset_frames` is the capture frame at which the cue's frame 0 is expected, INCLUDING the calibrated path latency (the operator states
    it; 0 for a digital buffer). It must be a non-negative integer inside the capture, otherwise the call is refused. When it is None the
    common origin is ESTIMATED (the median of the channels' first markers) and the absolute deviation is NOT assessed: an origin estimated
    from the data it judges proves nothing about absolute alignment. Either way the EFFECTIVE origin is determined first and then used to
    check coverage: the capture must hold the whole intended span, `[origin, origin + expected_frames)`, and the origin must not precede
    the start of the capture. Without `capture_frames` and `expected_frames` coverage is NOT assessed and there is no verdict.

    TESTS, each against the I04 tolerance (within one block, at most 1 ms; no replacement threshold is invented):
      * relative alignment: at every marker index the channels that have one must agree with each other (max - min of the deviations).
        Channels may legitimately hold different numbers of markers (different authored offsets): marker k of a channel is compared with
        marker k of the others (the same authored cycle); a marker with no partner is REPORTED (`unpaired_markers`), never silently
        dropped, and is still held to the stability and (when calibrated) absolute tests;
      * stability: every marker must stay within the tolerance of its own channel's first marker (accumulating drift);
      * absolute: only when the origin was stated, the deviation from the authored time.
    The verdict also needs at least MIN_CHANNELS channels, MIN_MARKERS markers per channel and MIN_MARKERS compared marker pairs,
    exactly the expected number of markers on every channel (missing or extra is inconclusive) and the coverage above.
    Raises MeasurementRefused when the inputs cannot be compared (rate, layout, class, offset, malformed expectation)."""
    if evidence_class not in EVIDENCE_CLASSES:
        raise MeasurementRefused(f'evidence_class must be one of {EVIDENCE_CLASSES}')
    if not (_is_int(rate) and rate > 0 and _is_int(block_frames) and block_frames > 0):
        raise MeasurementRefused('rate and block size must be positive integers')
    if expected_rate is not None and expected_rate != rate:
        raise MeasurementRefused(f'the expectation was authored for {expected_rate} Hz, the capture is {rate} Hz: not comparable')
    if stream_channels is not None and capture_channels is not None and stream_channels != capture_channels:
        raise MeasurementRefused(f'the expectation is for a {stream_channels}-channel stream, the capture has {capture_channels} channels: not comparable')
    if not isinstance(expected, dict) or len(found_by_channel) > MAX_CAPTURE_CHANNELS or sum(len(v) for v in expected.values()) > MAX_MARKERS:
        raise MeasurementRefused('capture or expectation exceeds the experimental bounds')
    for ch, exp in expected.items():
        if not (_is_int(ch) and ch >= 1 and isinstance(exp, (list, tuple)) and all(_is_int(x) and x >= 0 for x in exp)
                and all(b > a for a, b in zip(exp, exp[1:]))):
            raise MeasurementRefused(f'expected markers of channel {ch!r} are not a strictly increasing list of non-negative integers')
        if expected_frames is not None and exp and exp[-1] >= expected_frames:
            raise MeasurementRefused(f'channel {ch}: an expected marker lies beyond the intended span of {expected_frames} frames')
    for name, v in (('capture_frames', capture_frames), ('expected_frames', expected_frames)):
        if v is not None and not (_is_int(v) and v >= 0):
            raise MeasurementRefused(f'{name} must be a non-negative integer')
    if offset_frames is not None:
        if not (_is_int(offset_frames) and offset_frames >= 0):
            raise MeasurementRefused(f'--offset-frames {offset_frames!r} is impossible: it must be a non-negative integer (the cue cannot start before the capture)')
        if capture_frames is not None and offset_frames >= capture_frames:
            raise MeasurementRefused(f'--offset-frames {offset_frames} is at or beyond the end of the {capture_frames}-frame capture')
    tol = tolerance_frames(rate, block_frames)
    problems, report = [], {}
    if len(expected) < MIN_CHANNELS:
        problems.append(f'{len(expected)} expected channel(s): at least {MIN_CHANNELS} are needed to express relative alignment')
    stated = offset_frames is not None or evidence_class == 'digital'
    raw = {}
    for ch, exp in sorted(expected.items()):
        if not (1 <= ch <= len(found_by_channel)):
            report[ch] = {'conclusive': False, 'reason': 'channel not in the capture'}
        elif len(exp) < MIN_MARKERS:
            report[ch] = {'conclusive': False, 'reason': f'{len(exp)} expected marker(s): at least {MIN_MARKERS} are needed'}
        elif len(found_by_channel[ch - 1]) != len(exp):
            report[ch] = {'conclusive': False, 'reason': f'{len(found_by_channel[ch - 1])} onsets found, {len(exp)} expected',
                          'onsets': list(found_by_channel[ch - 1][:MAX_UNPAIRED_LISTED])}
        else:
            raw[ch] = [f - e for f, e in zip(found_by_channel[ch - 1], exp)]
    # 1. the EFFECTIVE origin, before any coverage is judged
    if stated:
        origin = offset_frames if offset_frames is not None else 0
    elif raw:
        origin = _median_int([d[0] for d in raw.values()])
    else:
        origin = None
    # 2. coverage of the intended span, at both ends, for a stated and an estimated origin alike
    coverage = {'assessed': capture_frames is not None and expected_frames is not None, 'capture_frames': capture_frames,
                'expected_frames': expected_frames, 'origin': origin, 'required_end': None, 'ok': None}
    if not coverage['assessed']:
        problems.append('capture coverage was not assessed (the capture length and the intended duration are both needed): no verdict')
    elif origin is not None:
        coverage['required_end'] = origin + expected_frames
        if origin < 0:
            problems.append(f'the cue origin would lie at capture frame {origin}, before the capture began: the start of the cue is not captured')
        if capture_frames < origin + expected_frames:
            problems.append(f'capture truncated: {capture_frames} frames captured, {origin + expected_frames} needed (origin {origin} + {expected_frames} intended)')
        coverage['ok'] = origin >= 0 and capture_frames >= origin + expected_frames
    base = origin or 0
    dev = {ch: [x - base for x in d] for ch, d in raw.items()}
    for ch, d in dev.items():
        exp = expected[ch]
        slope = _slope(exp, d)
        stab = max(abs(x - d[0]) for x in d)
        report[ch] = {'conclusive': True, 'onsets': found_by_channel[ch - 1][:MAX_UNPAIRED_LISTED], 'onset_count': len(d), 'deviation_frames': d[:MAX_UNPAIRED_LISTED],
                      'max_abs_deviation_frames': max(map(abs, d)), 'drift_frames_per_s': slope * rate, 'drift_ppm': slope * 1e6,
                      'max_excursion_from_first_marker_frames': stab, 'stable': stab <= tol,
                      'within_tolerance': None if not stated else max(map(abs, d)) <= tol}
    channels_ok = bool(dev) and len(dev) == len(expected)
    # 3. relative alignment by marker index; unmatched markers are counted and listed, not dropped
    longest = max((len(d) for d in dev.values()), default=0)
    spread, unpaired, n_unpaired = [], [], 0
    for k in range(longest):
        have = {ch: d[k] for ch, d in dev.items() if k < len(d)}
        if len(have) >= 2:
            spread.append(max(have.values()) - min(have.values()))
        else:
            for ch in have:
                n_unpaired += 1
                if len(unpaired) < MAX_UNPAIRED_LISTED:
                    unpaired.append({'channel': ch, 'marker_index': k, 'expected_frame': expected[ch][k]})
    relative_ok = len(spread) >= MIN_MARKERS and max(spread) <= tol
    ref = min(dev) if dev else None
    rel_drift = {}
    for ch, d in dev.items():
        m = min(len(d), len(dev[ref])) if ref else 0
        if ch != ref and m >= 2:
            rel_drift[ch] = _slope(expected[ref][:m], [x - y for x, y in zip(d[:m], dev[ref][:m])]) * 1e6
    stable_ok = channels_ok and all(r['stable'] for r in report.values() if r.get('conclusive'))
    absolute = None if not stated else (channels_ok and all(r['within_tolerance'] for r in report.values() if r.get('conclusive')))
    verdict = bool(channels_ok and not problems and relative_ok and stable_ok and absolute is not False and coverage['ok'])
    firsts = {ch: d[0] for ch, d in dev.items()}
    rel = {ch: v - min(firsts.values()) for ch, v in firsts.items()} if firsts else {}
    basis = ('calibrated: the cue origin was stated (including path latency), so absolute alignment is assessed' if stated else
             'relative only: the cue origin was ESTIMATED from the markers it judges, so absolute alignment is NOT assessed and is not claimed')
    return {'evidence_class': evidence_class, 'tolerance_frames': tol, 'rate': rate, 'block_frames': block_frames, 'channels': report,
            'problems': problems, 'cue_start_in_capture_frames': origin, 'cue_start_stated': stated,
            'common_offset_estimated_from_data': not stated, 'absolute_assessed': stated, 'alignment_basis': basis,
            'verdict_scope': ('relative alignment, stability and absolute alignment' if stated else 'relative alignment and stability ONLY (absolute alignment not assessed)'),
            'coverage': coverage, 'relative_ok': relative_ok, 'relative_pairs_compared': len(spread), 'unpaired_marker_count': n_unpaired,
            'unpaired_markers': unpaired, 'max_relative_divergence_frames': max(spread, default=None),
            'relative_drift_ppm_vs_reference': rel_drift, 'reference_channel': ref, 'stable_ok': stable_ok, 'absolute_ok': absolute,
            'relative_start_frames': rel, 'relative_start_ms': {ch: v * 1000.0 / rate for ch, v in rel.items()},
            'capture_frames': capture_frames, 'expected_frames': expected_frames,
            'all_conclusive_and_within_tolerance': verdict,
            'meaning': {'digital': 'scheduler and renderer only; says nothing about the interface or the analogue path',
                        'loopback': 'the interface and its converters are included; the loopback path adds its own latency, which must be calibrated out',
                        'external': 'an independent instrument; the strongest class'}[evidence_class]}


def _slope(xs, ys) -> float:
    """Least-squares slope of deviation against expected frame (frames of deviation per frame of time)."""
    n = min(len(xs), len(ys))
    if n < 2:
        return 0.0
    xs, ys = xs[:n], ys[:n]
    mx, my = sum(xs) / n, sum(ys) / n
    den = sum((x - mx) ** 2 for x in xs)
    return 0.0 if den == 0 else sum((x - mx) * (y - my) for x, y in zip(xs, ys)) / den


# ---- release and STOP (investigation I05) -------------------------------------------------------------------------------------------
# Alignment uses sparse markers; the END of a sound needs a continuous signal (scenario.release_cue), because a sparse signal's own
# silences look like a release. The capture and the host do not share a clock, so the STOP is placed in the capture from the STREAM
# timeline: the tone's own onset in the capture anchors cue frame 0 (whatever the converter and path latency is: it is the same at the
# onset and at the end), and the STOP arrived when `submitted - queued` frames had been played out. What is measured is therefore the
# audible END against the model of the driver-reported queue plus the authored release; the key-press-to-command part is not in it.
RELEASE_LEVELS_DBFS = (-30.0, -40.0, -50.0, -60.0)
ONSET_LEVEL_DBFS = -40.0                     # the tone peaks near -26 dBFS: the first sample above -40 dBFS anchors cue frame 0 within about 2 frames
MAX_RELEASE_CAPTURE_S = 600                  # a release capture is seconds long; this keeps the analysis bounded
RELEASE_ESTABLISHES = (
    'how long after the moment the stream timeline says STOP arrived the tone was still audible above each level, in frames and ms',
    'whether that agrees with the model: frames still queued at STOP (as the driver reported) plus the authored release ramp',
    'whether an abort (drop) silences the output at the audible position of the STOP, as the driver claimed',
)
RELEASE_DOES_NOT_ESTABLISH = (
    'the delay between a physical key press (or any controller event) and the software receiving the command: the command here is issued by the tool',
    'wall-clock STOP-to-silence independent of the stream timeline: the capture clock and the host clock are not correlated (it needs a STOP indicator recorded by the capture itself)',
    'any judgement of how the release SOUNDS: the listening acceptance is a separate step',
    'any figure for a device, cable or monitor other than the ones in the loop when the capture was made',
)


class StreamingLevels:
    """Per channel, the first and the last frame at which the absolute value reaches each of the given levels. Memory is channels x levels."""
    SUB = 256

    def __init__(self, n_channels: int, levels_dbfs):
        self.levels = tuple(levels_dbfs)
        self.thr = [10 ** (v / 20) for v in self.levels]
        self.first = [[None] * len(self.thr) for _ in range(n_channels)]
        self.last = [[None] * len(self.thr) for _ in range(n_channels)]
        self.pos = 0

    def feed(self, chans: list) -> None:
        n = len(chans[0]) if chans else 0
        for c, x in enumerate(chans):
            first, last = self.first[c], self.last[c]
            for a in range(0, n, self.SUB):
                sub = x[a:a + self.SUB]
                m = max(map(abs, sub))
                for i, thr in enumerate(self.thr):
                    if m < thr:
                        continue
                    if first[i] is None:
                        first[i] = self.pos + a + next(j for j, v in enumerate(sub) if abs(v) >= thr)
                    last[i] = self.pos + a + next(j for j in range(len(sub) - 1, -1, -1) if abs(sub[j]) >= thr)
        self.pos += n


def stream_levels(path: str, levels_dbfs=RELEASE_LEVELS_DBFS + (ONSET_LEVEL_DBFS,), chunk_frames: int = 48000):
    """(rate, frames read, StreamingLevels) of a short PCM WAV capture, read in bounded chunks."""
    levels = tuple(dict.fromkeys(levels_dbfs))
    with wave.open(path, 'rb') as w:
        ch, width, rate, total = w.getnchannels(), w.getsampwidth(), w.getframerate(), w.getnframes()
        if not (1 <= ch <= MAX_CAPTURE_CHANNELS and rate > 0 and total / rate <= MAX_RELEASE_CAPTURE_S):
            raise MeasurementRefused(f'a release capture of {ch} channels, {total / max(rate, 1):.0f} s is outside the experimental bounds '
                                     f'({MAX_CAPTURE_CHANNELS} channels, {MAX_RELEASE_CAPTURE_S} s)')
        det = StreamingLevels(ch, levels)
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
    return rate, read, det


def release_analysis(det, rate: int, capture_frames: int, report: dict, cycle: int, evidence_class: str, channels=None) -> dict:
    """The audible end of the release tone against the stream timeline of the SAME run (`report`: the play-test report, cycle `cycle`).
    Refuses (MeasurementRefused) a report that is not a finished tone STOP run on the same rate; everything else is reported as
    inconclusive with its reason. No threshold is applied: the figures are the result, the owner decides what they mean."""
    if evidence_class not in EVIDENCE_CLASSES:
        raise MeasurementRefused(f'evidence_class must be one of {EVIDENCE_CLASSES}')
    if not isinstance(report, dict) or report.get('signal') != 'tone' or report.get('scenario') not in ('start-stop', 'abort'):
        raise MeasurementRefused('the report is not from a `play-test --signal tone` run with the start-stop or abort scenario')
    if report.get('rate') != rate:
        raise MeasurementRefused(f'the run was at {report.get("rate")!r} Hz, the capture is {rate} Hz: not comparable')
    cycles = report.get('cycles')
    if not (isinstance(cycles, list) and _is_int(cycle) and 0 <= cycle < len(cycles)) or not isinstance(cycles[cycle].get('stop_timeline'), dict):
        raise MeasurementRefused(f'the report has no STOP timeline for cycle {cycle}')
    tl = cycles[cycle]['stop_timeline']
    problems = []
    if report.get('unexpected_failure') or (report.get('final') or {}).get('output_failed'):
        problems.append('the run itself reported a failure: its timeline does not describe a normal STOP')
    try:
        pos, qs = tl['model']['audible_position_at_stop_frames'], tl['device']['queue_frames_at_stop']
        predicted = tl['model']['predicted_after_abort_frames' if report['scenario'] == 'abort' else 'predicted_stop_to_silence_frames']
    except (KeyError, TypeError):
        raise MeasurementRefused('the STOP timeline is incomplete')
    if not all(_is_int(v) for v in (pos, qs, predicted)):
        problems.append('the driver did not report the queue depth at STOP: the model cannot place the STOP in the capture')
    if capture_frames < 1:
        problems.append('empty capture')
    levels = det.levels
    if ONSET_LEVEL_DBFS not in levels:
        raise MeasurementRefused('the onset level was not analysed')
    oi = levels.index(ONSET_LEVEL_DBFS)
    cols = sorted(set(channels) if channels else range(1, det.channels_in_capture + 1))
    out_ch = {}
    for ch in cols:
        if not 1 <= ch <= det.channels_in_capture:
            out_ch[ch] = {'conclusive': False, 'reason': 'channel not in the capture'}
            continue
        first, last = det.first[ch - 1], det.last[ch - 1]
        if first[oi] is None:
            out_ch[ch] = {'conclusive': False, 'reason': f'no signal above {ONSET_LEVEL_DBFS} dBFS: no tone to anchor on'}
            continue
        onset = first[oi]
        row = {'conclusive': True, 'onset_frame': onset, 'last_frame_above_dbfs': {}, 'stop_to_silence_frames': {}, 'stop_to_silence_ms': {},
               'minus_prediction_frames': {}, 'unresolved_levels': []}
        if all(_is_int(v) for v in (pos, qs, predicted)):
            stop_in_capture = onset + pos
            row['stop_arrival_in_capture_frame'] = stop_in_capture
            if stop_in_capture >= capture_frames:
                row.update(conclusive=False, reason='the capture ends before the STOP arrives')
                out_ch[ch] = row
                continue
            for lv, l in zip(levels, last):
                if lv == ONSET_LEVEL_DBFS and lv not in RELEASE_LEVELS_DBFS:
                    continue
                key = f'{lv:g}'
                if l is None:
                    row['unresolved_levels'].append(key)
                elif l >= capture_frames - rate // 100:              # still above the level within 10 ms of the end of the capture
                    row['unresolved_levels'].append(key)
                else:
                    d = l - stop_in_capture
                    row['last_frame_above_dbfs'][key] = l
                    row['stop_to_silence_frames'][key] = d
                    row['stop_to_silence_ms'][key] = d * 1000.0 / rate
                    row['minus_prediction_frames'][key] = d - predicted
            if row['unresolved_levels'] and not row['stop_to_silence_frames']:
                row.update(conclusive=False, reason='the tone was still above every level at the end of the capture (it never ended, or the capture is too short)')
        else:
            row.update(conclusive=False, reason='no queue depth at STOP')
        out_ch[ch] = row
    ok = bool(out_ch) and all(r['conclusive'] for r in out_ch.values()) and not problems
    return {'evidence_class': evidence_class, 'scenario': report['scenario'], 'cycle': cycle, 'rate': rate, 'capture_frames': capture_frames,
            'levels_dbfs': list(levels), 'onset_level_dbfs': ONSET_LEVEL_DBFS, 'channels': out_ch, 'problems': problems,
            'prediction': {'frames': predicted, 'ms': None if not _is_int(predicted) else predicted * 1000.0 / rate,
                           'basis': 'abort: the queue is dropped, the output should stop at the audible position of the STOP' if report['scenario'] == 'abort'
                           else 'queued frames at STOP plus the authored release ramp'},
            'run_timeline': tl, 'conclusive': ok,
            'establishes': list(RELEASE_ESTABLISHES), 'does_not_establish': list(RELEASE_DOES_NOT_ESTABLISH),
            'qualification': 'NOT a qualification: no acceptance threshold is applied; the owner decides what the figures mean (I05 stays NOT RUN until a dated record exists)'}
