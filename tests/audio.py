"""Deterministic reference signals for loudness tests (ADR 0022, investigation I11). Pure Python, no ffmpeg.

Reference values (BS.1770 / EBU Tech 3341): a full-scale 997 Hz sine in ONE channel measures -3.01 LUFS; the same
sine in BOTH channels of a stereo file measures its own dBFS level in LUFS (K-weighting gain at 997 Hz offsets the
-0.691 constant), so stereo 997 Hz at -23 dBFS peak is -23.0 LUFS. A mono file is a single channel: -3.01 LU lower.
"""
import array
import math
import os
import wave

RATE = 48000


def sine(db: float, freq: float = 997.0, secs: float = 3.0, rate: int = RATE, phase: float = 0.0, fade: float = 0.0):
    a = 10 ** (db / 20)
    n = int(secs * rate)
    out = []
    for i in range(n):
        env = 1.0
        if fade:
            t = i / rate
            env = min(1.0, t / fade, (secs - t) / fade)
        out.append(a * env * math.sin(2 * math.pi * freq * i / rate + phase))
    return out


def write_wav(path: str, channels, rate: int = RATE) -> str:
    n = len(channels[0])
    buf = array.array('h')
    for i in range(n):
        for c in channels:
            buf.append(max(-32768, min(32767, int(round(c[i] * 32767)))))
    with wave.open(path, 'wb') as w:
        w.setnchannels(len(channels))
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(buf.tobytes())
    return path


def build_fixtures(d: str) -> dict:
    """The named fixture set, with the documented reference value of each (LUFS, dBTP) or None for unmeasurable."""
    f = {}

    def put(name, chans, rate=RATE):
        f[name] = write_wav(os.path.join(d, name + '.wav'), chans, rate)
    put('stereo_m23', [sine(-23), sine(-23)])
    put('stereo_m12', [sine(-12), sine(-12)])
    put('stereo_m33', [sine(-33), sine(-33)])
    put('mono_m23', [sine(-23)])
    put('asym', [sine(-20), sine(-30)])
    put('silence', [[0.0] * (3 * RATE)] * 2)
    put('near_silence', [sine(-80), sine(-80)])
    put('short_100ms', [sine(-20, secs=0.1)] * 2)
    put('short_300ms', [sine(-20, secs=0.3)] * 2)
    put('short_500ms', [sine(-20, secs=0.5)] * 2)
    put('stereo_m20_44k', [sine(-20, rate=44100)] * 2, 44100)
    # fs/4 sine at 45 degrees: every sample is 0.707 of the waveform peak, so the TRUE peak (-1.0 dBFS) exceeds
    # the SAMPLE peak (-4.0 dBFS) by 3 dB. Faded in/out so no start transient adds its own ringing.
    put('isp_fade', [sine(-1, freq=12000, phase=math.pi / 4, fade=0.1)] * 2)
    return f


# documented reference results: (integrated LUFS, true peak dBTP) of the generated signals
REFERENCE = {
    'stereo_m23': (-23.0, -23.0),
    'stereo_m12': (-12.0, -12.0),
    'stereo_m33': (-33.0, -33.0),
    'mono_m23': (-26.0, -23.0),
    'asym': (-22.6, -20.0),
    'short_500ms': (-20.0, -20.0),
    'stereo_m20_44k': (-20.0, -20.0),
    'isp_fade': (2.3, -1.0),
}
UNMEASURABLE = {'silence': 'silent', 'near_silence': 'below the measurement gate', 'short_100ms': 'too short',
                'short_300ms': 'too short'}
LUFS_TOLERANCE = 0.15     # LU: the analyser prints 0.1 LU steps
PEAK_TOLERANCE = 0.15     # dB: 0.1 dB steps, plus conservative oversampling error (see docs/INVESTIGATIONS-I11.md)
