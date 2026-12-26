"""Shared test helpers. FakePlayer is SIMULATED; MpvPlayer tests use real mpv."""
import os
import queue
import shutil
import subprocess
import tempfile
import unittest

HAVE_MEDIA_TOOLS = all(shutil.which(t) for t in ('mpv', 'ffmpeg', 'ffprobe'))
needs_media = unittest.skipUnless(HAVE_MEDIA_TOOLS, 'mpv/ffmpeg/ffprobe not installed')


def make_wav(path: str, seconds: float = 0.5, freq: int = 440) -> str:
    subprocess.run(['ffmpeg', '-nostdin', '-v', 'error', '-y', '-f', 'lavfi', '-i',
                    f'sine=frequency={freq}:duration={seconds}', '-ar', '48000', '-ac', '2', path], check=True)
    return path


def read_bytes(path):
    with open(path, 'rb') as f:
        return f.read()


def write_bytes(path, data):
    with open(path, 'wb') as f:
        f.write(data)


def touch_files(directory: str, names) -> None:
    for n in names:
        with open(os.path.join(directory, n), 'wb') as f:
            f.write(b'x')


class TempDirCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix='cue-test-')
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)


class FakePlayer:
    """Records play/stop intents; tests deliver lifecycle events by hand."""
    def __init__(self, fail_play: Exception | None = None):
        self.plays, self.stops, self.closed = [], [], False
        self.gains = []          # attenuation pinned to each play (0.0 when the legacy two-argument call is made)
        self.fail_play = fail_play

    def play(self, session, path, gain_db=0.0):
        if self.fail_play:
            raise self.fail_play
        self.plays.append((session, path))
        self.gains.append(gain_db)

    def stop(self, session):
        self.stops.append(session)

    def close(self):
        self.closed = True


class EventSink:
    def __init__(self):
        self.q = queue.Queue()
        self.log = []

    def __call__(self, event, session, detail=None):
        self.log.append((event, session, detail))
        self.q.put((event, session, detail))

    def wait(self, *events, timeout=15):
        """Return the next event whose name is in `events` (others are skipped, but kept in .log)."""
        while True:
            ev = self.q.get(timeout=timeout)
            if ev[0] in events:
                return ev


def make_wav_py(path: str, seconds: float = 0.1, freq: int = 440) -> str:
    """Fast valid WAV (no subprocess) for bulk tests."""
    import math
    import struct
    import wave
    rate = 8000
    with wave.open(path, 'wb') as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(b''.join(struct.pack('<h', int(8000 * math.sin(2 * math.pi * freq * i / rate)))
                               for i in range(int(rate * seconds))))
    return path
