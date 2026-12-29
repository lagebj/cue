"""PCM formats, quantisation and channel interleaving for the experimental output path.

Gain is never applied here (the scheduler's backend applies the authored and pinned gain exactly once); this module only converts
already-scaled linear samples. A sample outside [-1, 1] is REFUSED, never clipped: the V5 headroom admission guarantees it cannot
occur for an admitted cue, so seeing one means the contract was broken somewhere.
"""
import math
import sys
from array import array

if sys.byteorder != 'little':          # the ALSA formats used are little-endian; refuse rather than byte-swap silently
    raise ImportError('experimental PCM tooling supports little-endian hosts only')

FORMATS = {                           # name -> (array typecode, bytes per sample, full scale or None for float)
    'S16_LE': ('h', 2, 32767),
    'S32_LE': ('i', 4, 2147483647),
    'FLOAT_LE': ('f', 4, None),
}
MAX_CHANNELS = 32
MAX_BLOCK_FRAMES = 1 << 16


class PcmRangeError(ValueError):
    """A sample outside [-1, 1] or not finite: refused, never clipped."""


def bytes_per_frame(fmt: str, channels: int) -> int:
    return FORMATS[fmt][1] * channels


def dbfs_to_linear(db: float) -> float:
    return 10.0 ** (db / 20.0)


def _quantise(values, fmt: str) -> array:
    code, _, full = FORMATS[fmt]
    out = array(code)
    for v in values:
        if not math.isfinite(v) or v > 1.0 or v < -1.0:
            raise PcmRangeError(f'sample {v!r} is outside [-1, 1]: refused, not clipped')
        out.append(v if full is None else int(round(v * full)))
    return out


def interleave(channels: dict, n_channels: int, frames: int, fmt: str) -> bytes:
    """`channels`: {1-based device channel: sequence of `frames` linear samples}. Every channel not named is exact digital silence.
    Returns the interleaved little-endian bytes of `frames` frames."""
    if fmt not in FORMATS:
        raise ValueError(f'unsupported format {fmt!r}')
    if not (isinstance(n_channels, int) and 1 <= n_channels <= MAX_CHANNELS):
        raise ValueError(f'channel count {n_channels!r} out of range')
    if not (isinstance(frames, int) and 0 <= frames <= MAX_BLOCK_FRAMES):
        raise ValueError(f'block of {frames!r} frames out of range (bounded at {MAX_BLOCK_FRAMES})')
    code = FORMATS[fmt][0]
    buf = array(code, bytes(FORMATS[fmt][1] * n_channels * frames))
    for ch, data in channels.items():
        if not (isinstance(ch, int) and 1 <= ch <= n_channels):
            raise ValueError(f'channel {ch!r} does not exist on a {n_channels}-channel stream')
        if len(data) != frames:
            raise ValueError(f'channel {ch} has {len(data)} samples for a block of {frames} frames')
        buf[ch - 1::n_channels] = _quantise(data, fmt)
    return buf.tobytes()


def deinterleave(data: bytes, n_channels: int, fmt: str) -> list:
    """The inverse: one list of linear samples per channel (used by the measurement code and the tests)."""
    code, width, full = FORMATS[fmt]
    if len(data) % (width * n_channels):
        raise ValueError('byte count is not a whole number of frames')
    a = array(code)
    a.frombytes(data)
    scale = 1.0 if full is None else 1.0 / full
    return [[x * scale for x in a[c::n_channels]] for c in range(n_channels)]
