"""A synthetic two-bus test cue with MARKER PULSES at authored positions, built on the existing V5 plan types.

Bus A carries a looping pulse asset from frame 0; Bus B carries the same kind of asset offset by a fixed number of frames. Because
the marker positions are authored arithmetic (not read back from the renderer), the expected onset of every pulse on every output
channel is known independently of the code under test. All values are original synthetic data; nothing here is show audio.
"""
import math

from cue.domain.model import ContentDigest, Cue, Extent, Layer, Termination
from cue.schedule import plan as P
from cue.schedule.sim import AssetData

DIGEST = ContentDigest('sha256', 'b' * 64)       # a fixture binding, not a content hash of real audio
PULSE_FRAMES = 24                                # pulse width
AMPLITUDE = 0.15                                # with the authored -6 dB gain the peak is about -22.5 dBFS: inside the -20 dBFS experimental ceiling


def pulse_asset(period: int, left_at: int, right_at: int) -> AssetData:
    """`period` frames: a pulse of PULSE_FRAMES at `left_at` in the left channel and another at `right_at` in the right."""
    def ch(at):
        return tuple(AMPLITUDE if at <= i < at + PULSE_FRAMES else 0.0 for i in range(period))
    return AssetData(ch(left_at), ch(right_at), DIGEST)


def two_bus_cue(rate: int = 48000, period: int = 4800, offset_b: int = 2400, cycles: int | None = None, cue_id: str = 'v6-two-bus'):
    """Returns (plan, data, markers) where markers[(bus, side)] = (first onset frame offset within the layer, period).
    `cycles` None = until-stop loops (operator-ended); an integer = that many plays of the loop region (finite)."""
    a = pulse_asset(period, 100, 1100)
    b = pulse_asset(period, 300, 1300)
    n = period
    repeat = P.UntilStop() if cycles is None else P.Times(cycles)
    spec_a = P.LayerSpec('la', 0, P.Loop(P.Region(0, n), repeat), P.StopAt.IMMEDIATE, fade_frames=rate // 100, gain_db=-6.0)
    spec_b = P.LayerSpec('lb', offset_b, P.Loop(P.Region(0, n), repeat), P.StopAt.IMMEDIATE, fade_frames=rate // 100, gain_db=-6.0)
    indefinite = cycles is None
    cue = Cue(cue_id, 'v6 two bus', Termination.OPERATOR_ENDED if indefinite else Termination.FINITE,
              (Layer('la', 'x1', 'A', Extent.INDEFINITE if indefinite else Extent.FINITE),
               Layer('lb', 'x2', 'B', Extent.INDEFINITE if indefinite else Extent.FINITE)))
    prepared = (P.PreparedAsset('x1', DIGEST, n, rate, 2, a.peak), P.PreparedAsset('x2', DIGEST, n, rate, 2, b.peak))
    plan = P.CuePlan(cue, rate, (spec_a, spec_b), prepared, rate // 20)
    data = {'x1': a, 'x2': b}
    markers = {('A', 'left'): (100, period, 0), ('A', 'right'): (1100, period, 0), ('B', 'left'): (300, period, offset_b),
               ('B', 'right'): (1300, period, offset_b)}
    return plan, data, markers


def expected_onsets(markers: dict, route: dict, total_frames: int, cycles: int | None = None) -> dict:
    """{device channel: [expected onset frames]} for the authored markers, for pulses that start before `total_frames`, from authored
    arithmetic only. `cycles` limits a finite cue to its authored number of plays. `route`: {bus: (left channel, right channel)} (1-based)."""
    out = {}
    for (bus, side), (pos, period, offset) in markers.items():
        ch = route[bus][0 if side == 'left' else 1]
        f, lst = offset + pos, []
        while f + PULSE_FRAMES < total_frames and (cycles is None or len(lst) < cycles):
            lst.append(f)
            f += period
        out[ch] = lst
    return out


# ---- the release signal (investigation I05) --------------------------------------------------------------------------------------
# The marker cue above is deliberately sparse (short pulses, long silences): that is right for alignment and drift, and wrong for the end
# of a sound, because its own silences are indistinguishable from a release. I05 therefore uses a separate, original, CONTINUOUS low-level
# tone: one sine per bus, an exact whole number of cycles per loop (a seamless loop, no seam artefact), at an authored peak of
# TONE_PEAK before the authored -6 dB gain (about -26 dBFS: inside the -20 dBFS experimental ceiling). It sounds until STOP; the
# authored release ramp (rate // 100 frames) is then the only thing that ends it.
TONE_PEAK = 0.1
TONE_HZ = {'A': 1000, 'B': 1500}          # whole multiples of 10 Hz: a loop of rate // 10 frames holds a whole number of cycles


def tone_asset(period: int, hz: int, rate: int, peak: float = TONE_PEAK) -> AssetData:
    if period * hz % rate:
        raise ValueError(f'{hz} Hz does not fit a whole number of cycles in {period} frames at {rate} Hz: the loop would click')
    x = tuple(peak * math.sin(2 * math.pi * hz * i / rate) for i in range(period))
    return AssetData(x, x, DIGEST)


def release_cue(rate: int = 48000, cue_id: str = 'v6-release-tone'):
    """(plan, data, info): a continuous tone on bus A and on bus B, operator-ended (loops until STOP). `info` carries what the analysis
    needs from the AUTHORED values (the release length in frames), never from the renderer."""
    if rate % 10:
        raise ValueError('the release signal needs a sample rate divisible by 10')
    period = rate // 10
    a, b = tone_asset(period, TONE_HZ['A'], rate), tone_asset(period, TONE_HZ['B'], rate)
    fade = rate // 100
    spec_a = P.LayerSpec('la', 0, P.Loop(P.Region(0, period), P.UntilStop()), P.StopAt.IMMEDIATE, fade_frames=fade, gain_db=-6.0)
    spec_b = P.LayerSpec('lb', 0, P.Loop(P.Region(0, period), P.UntilStop()), P.StopAt.IMMEDIATE, fade_frames=fade, gain_db=-6.0)
    cue = Cue(cue_id, 'v6 release tone', Termination.OPERATOR_ENDED,
              (Layer('la', 'x1', 'A', Extent.INDEFINITE), Layer('lb', 'x2', 'B', Extent.INDEFINITE)))
    prepared = (P.PreparedAsset('x1', DIGEST, period, rate, 2, a.peak), P.PreparedAsset('x2', DIGEST, period, rate, 2, b.peak))
    plan = P.CuePlan(cue, rate, (spec_a, spec_b), prepared, rate // 20)
    return plan, {'x1': a, 'x2': b}, {'release_frames': fade, 'loop_frames': period, 'tone_hz': dict(TONE_HZ), 'tone_peak_before_gain': TONE_PEAK}
