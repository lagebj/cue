"""CPU cost of the reference renderer plus PCM path, measured in the CURRENT environment (never an OptiPlex result unless an operator ran
it there). Reports real-time factor = audio seconds produced per CPU second; below 1.0 the path cannot keep up."""
import time

from . import output as O
from .runner import build_rig


def run(seconds: float, rate: int = 48000, block: int = 256) -> dict:
    dev = O.FakeOutput(capture_limit_frames=1 << 22)
    ph, _ = build_rig(dev, rate=rate, block=block)
    ph.open()
    ph.go()
    n = int(seconds * rate) // block
    c0, t0 = time.process_time(), time.perf_counter()
    ph.pump(n)
    cpu, wall = time.process_time() - c0, time.perf_counter() - t0
    audio_s = ph.stats.frames_rendered / rate
    return {'environment': 'whatever ran this command: NOT an OptiPlex measurement unless the operator ran it there',
            'audio_seconds': audio_s, 'cpu_seconds': cpu, 'wall_seconds': wall, 'realtime_factor_cpu': audio_s / cpu if cpu else None,
            'max_block_ms': ph.stats.max_block_s * 1000, 'block_budget_ms': block * 1000 / rate, 'deadline_misses': ph.stats.deadline_misses,
            'layers': 2, 'channels': 4, 'format': 'S32_LE', 'block_frames': block}
