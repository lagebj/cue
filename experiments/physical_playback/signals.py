"""Short, bounded, low-level synthetic test signals with an unambiguous CHANNEL IDENTITY (investigation I03).

Channel k is identified by COUNT, not pitch: k short bursts, then silence. A listener (or a meter) can tell channel 3 from channel 4
without perfect pitch, and a pitch table is added only as a second cue. Exactly one channel carries signal; every other channel of
the stream is exact digital zero, so any sound heard elsewhere is mirroring, a hardware mix or a wrong assumption, not the signal.

Hard limits (refused, never clamped): level at most MAX_LEVEL_DBFS, duration at most MAX_SECONDS, at most MAX_CHANNEL bursts.
Nothing here opens a device or sounds anything: it only builds samples.
"""
import math

from . import pcm

MAX_LEVEL_DBFS = -20.0         # hard ceiling of any experimental test signal
DEFAULT_LEVEL_DBFS = -40.0     # the default: quiet enough to start with monitors at a reduced level
MAX_SECONDS = 4.0
SILENCE_STEP_S = 2.0           # the 'nothing should sound' step of a mapping run
BURST_S = 0.12
GAP_S = 0.18
FADE_S = 0.01                  # raised-cosine edges: no click
LEAD_S = 0.25                  # digital silence before the first burst
TAIL_S = 0.25
MAX_CHANNEL = 8
BASE_HZ = 440.0
TONES_HZ = (440.0, 554.4, 659.3, 784.0, 880.0, 988.0, 1175.0, 1319.0)    # a second, redundant cue per channel number


class SignalRefused(ValueError):
    pass


def burst_count(channel: int) -> int:
    return channel


def duration_s(channel: int) -> float:
    return LEAD_S + channel * (BURST_S + GAP_S) + TAIL_S


def identity_signal(channel: int, rate: int, level_dbfs: float = DEFAULT_LEVEL_DBFS) -> list:
    """Mono samples of the identity signal of 1-based `channel`. Refuses anything unbounded or too loud."""
    if not (type(channel) is int and 1 <= channel <= MAX_CHANNEL):
        raise SignalRefused(f'channel {channel!r}: identity signals exist for channels 1 to {MAX_CHANNEL}')
    if not (type(rate) is int and 8000 <= rate <= 192000):
        raise SignalRefused(f'sample rate {rate!r} out of range')
    if not (isinstance(level_dbfs, (int, float)) and math.isfinite(level_dbfs) and level_dbfs <= MAX_LEVEL_DBFS):
        raise SignalRefused(f'level {level_dbfs!r} dBFS is above the experimental ceiling of {MAX_LEVEL_DBFS} dBFS')
    if duration_s(channel) > MAX_SECONDS:
        raise SignalRefused(f'channel {channel}: signal would exceed {MAX_SECONDS} s')
    amp = pcm.dbfs_to_linear(level_dbfs)
    n_lead, n_burst, n_gap, n_fade = (round(x * rate) for x in (LEAD_S, BURST_S, GAP_S, FADE_S))
    hz = TONES_HZ[channel - 1]
    out = [0.0] * n_lead
    for _ in range(channel):
        for i in range(n_burst):
            edge = min(1.0, i / n_fade, (n_burst - 1 - i) / n_fade)
            env = 0.5 - 0.5 * math.cos(math.pi * edge)
            out.append(amp * env * math.sin(2 * math.pi * hz * i / rate))
        out.extend([0.0] * n_gap)
    out.extend([0.0] * round(TAIL_S * rate))
    return out


def step_total_frames(channel: int, rate: int) -> int:
    """Frames of the identity signal of `channel`, from the same arithmetic `identity_signal` uses (what a complete step must submit)."""
    n_lead, n_burst, n_gap, n_tail = (round(x * rate) for x in (LEAD_S, BURST_S, GAP_S, TAIL_S))
    return n_lead + channel * (n_burst + n_gap) + n_tail


def silence_total_frames(seconds: float, rate: int) -> int:
    return round(seconds * rate)


def step_blocks(channel: int, n_channels: int, rate: int, fmt: str, level_dbfs: float = DEFAULT_LEVEL_DBFS, block_frames: int = 1024):
    """The identity signal of `channel` on an `n_channels`-wide stream as a sequence of bounded interleaved blocks (a generator: the
    whole signal is never held as one buffer). Every other channel is exact digital silence."""
    if not (isinstance(n_channels, int) and channel <= n_channels):
        raise SignalRefused(f'channel {channel} does not exist on a {n_channels!r}-channel stream')
    mono = identity_signal(channel, rate, level_dbfs)
    for a in range(0, len(mono), block_frames):
        chunk = mono[a:a + block_frames]
        yield pcm.interleave({channel: chunk}, n_channels, len(chunk), fmt)


def silence_blocks(seconds: float, n_channels: int, rate: int, fmt: str, block_frames: int = 1024):
    """Digital silence on every channel (the 'nothing should sound' check)."""
    if not (isinstance(seconds, (int, float)) and 0 < seconds <= MAX_SECONDS):
        raise SignalRefused(f'silence duration {seconds!r} s out of range')
    total = round(seconds * rate)
    for a in range(0, total, block_frames):
        n = min(block_frames, total - a)
        yield pcm.interleave({}, n_channels, n, fmt)
