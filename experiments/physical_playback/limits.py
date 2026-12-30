"""Explicit safety bounds of this TEMPORARY experimental tooling (not production resource limits, and not a statement about any
interface). Every value is validated BEFORE a device is opened or audio is generated, and the operator is told the total intended
sounding time before arming.

The 60-minute hardware investigation fits inside them: a single playback of up to one hour, up to two hours of sounding in total.
"""
import math

from . import output as O, pcm, signals
from .safety import Refused

MAX_PLAY_SECONDS = 3600.0          # one playback cycle
MAX_CYCLES = 100
MAX_TOTAL_SOUNDING_S = 7200.0      # all cycles of one command together
MIN_RATE, MAX_RATE = 8000, 192000
MAX_SOAK_SECONDS = 4 * 3600.0
MAX_BENCH_SECONDS = 60.0
MAX_EXPECTED_SECONDS = 7200.0
SILENCE_STEP_S = signals.SILENCE_STEP_S
MAX_JSON_INPUT_BYTES = 64 * 1024 * 1024
DRAIN_ALLOWANCE_S = 0.5            # the stream is stopped about this long after the last block in the playback scenarios


def integer(name, v, lo, hi):
    if type(v) is not int or not (lo <= v <= hi):
        raise Refused(f'{name} must be an integer from {lo} to {hi} (got {v!r})')
    return v


def number(name, v, lo, hi):
    if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v) or not (lo < v <= hi):
        raise Refused(f'{name} must be a finite number greater than {lo} and at most {hi} (got {v!r})')
    return float(v)


def check_stream(a) -> None:
    integer('--channels', a.channels, 1, pcm.MAX_CHANNELS)
    integer('--rate', a.rate, MIN_RATE, MAX_RATE)
    integer('--period', a.period, O.MIN_PERIOD_FRAMES, O.MAX_PERIOD_FRAMES)
    integer('--buffer', a.buffer, a.period if type(a.period) is int else O.MIN_PERIOD_FRAMES, O.MAX_BUFFER_FRAMES)
    if a.format not in pcm.FORMATS:
        raise Refused(f'--format {a.format!r} is not supported')


def check_level(level) -> float:
    if isinstance(level, bool) or not isinstance(level, (int, float)) or not math.isfinite(level) or level > signals.MAX_LEVEL_DBFS:
        raise Refused(f'--level must be a finite number of at most {signals.MAX_LEVEL_DBFS} dBFS (got {level!r})')
    return float(level)


def play_plan(a) -> dict:
    """Validated play-test limits and the intended sounding time (seconds, cycles, total)."""
    check_stream(a)
    if getattr(a, 'signal', 'markers') == 'tone':
        if a.scenario not in ('start-stop', 'abort'):
            raise Refused('--signal tone is the release signal (I05): it is operator-ended and exists for the start-stop and abort scenarios only')
        if a.rate % 10:
            raise Refused('--signal tone needs a sample rate divisible by 10 (a whole number of cycles per loop)')
    seconds = number('--seconds', a.seconds, 0.0, MAX_PLAY_SECONDS)
    cycles = integer('--cycles', a.cycles, 1, MAX_CYCLES)
    if a.scenario == 'natural':
        per = 3 * 4800 / a.rate + 2400 / a.rate       # three plays of the authored loop plus the authored bus offset
    else:
        per = seconds + 0.5                           # the pumped time plus the release and the bounded wait for the output to end
    total = per * cycles
    if total > MAX_TOTAL_SOUNDING_S:
        raise Refused(f'{cycles} cycle(s) of about {per:.1f} s = {total:.0f} s of sounding exceeds the experimental bound of {MAX_TOTAL_SOUNDING_S:.0f} s')
    return {'seconds_per_cycle': per, 'cycles': cycles, 'total_sounding_s': total}


def mapping_plan(a, plan) -> dict:
    check_stream(a)
    level = check_level(a.level)
    total = sum(signals.duration_s(s.channel) if s.channel else SILENCE_STEP_S for s in plan)
    return {'steps': len(plan), 'total_sounding_s': total, 'level_dbfs': level}


def check_soak(seconds) -> float:
    return number('--seconds', seconds, 0.0, MAX_SOAK_SECONDS)


def check_bench(seconds) -> float:
    return number('--seconds', seconds, 0.0, MAX_BENCH_SECONDS)


def check_expected(a) -> None:
    integer('--rate', a.rate, MIN_RATE, MAX_RATE)
    integer('--period', a.period, O.MIN_PERIOD_FRAMES, O.MAX_PERIOD_FRAMES)
    number('--seconds', a.seconds, 0.0, MAX_EXPECTED_SECONDS)
    integer('--offset-frames', a.offset_frames, 0, int(MAX_EXPECTED_SECONDS * MAX_RATE)) if a.offset_frames is not None else None


def read_json(path: str):
    import json
    import os
    if os.path.getsize(path) > MAX_JSON_INPUT_BYTES:
        raise Refused(f'{path} is larger than the experimental bound of {MAX_JSON_INPUT_BYTES} bytes')
    with open(path, encoding='utf-8') as f:
        return json.load(f)
