"""Audio validation using ffprobe (metadata inspection) and ffmpeg (decoding).

Metadata inspection alone does not establish file integrity; every candidate
is also fully decoded to a null sink. Decoding detects most corruption but
cannot prove a file is musically intact (e.g. a WAV truncated on a sample
boundary decodes cleanly).
"""
import json
import subprocess
from dataclasses import dataclass, replace

from .setlist import Cue, Discovery


@dataclass(frozen=True)
class ValidationResult:
    filename: str
    ok: bool
    duration: float | None = None
    problem: str | None = None


class Validator:
    def __init__(self, ffprobe: str = 'ffprobe', ffmpeg: str = 'ffmpeg', timeout: float = 300.0):
        self.ffprobe, self.ffmpeg, self.timeout = ffprobe, ffmpeg, timeout

    def _run(self, argv: list[str]) -> subprocess.CompletedProcess:
        return subprocess.run(argv, stdin=subprocess.DEVNULL, capture_output=True,
                              text=True, errors='replace', timeout=self.timeout)

    def validate(self, cue: Cue) -> ValidationResult:
        def bad(msg: str) -> ValidationResult:
            return ValidationResult(cue.filename, False, None, msg)
        try:
            with open(cue.path, 'rb') as f:
                f.read(1)
        except OSError as e:
            return bad(f'file not accessible: {e.strerror or e}')
        try:  # cue.path is absolute, so it can never be parsed as an option
            probe = self._run([self.ffprobe, '-v', 'error', '-show_entries',
                               'format=duration:stream=codec_type', '-of', 'json', '-i', cue.path])
        except (OSError, subprocess.SubprocessError) as e:
            return bad(f'cannot run ffprobe: {e}')
        if probe.returncode != 0:
            return bad(f'not readable as audio: {probe.stderr.strip() or "ffprobe failed"}')
        try:
            info = json.loads(probe.stdout or '{}')
        except ValueError:
            return bad('ffprobe produced unparseable output')
        if not any(s.get('codec_type') == 'audio' for s in info.get('streams', [])):
            return bad('no audio stream')
        try:
            duration = float(info.get('format', {}).get('duration'))
        except (TypeError, ValueError):
            duration = None
        if duration is not None and duration <= 0:
            return bad('zero duration')
        try:
            dec = self._run([self.ffmpeg, '-nostdin', '-v', 'error', '-xerror', '-i', cue.path,
                             '-map', '0:a:0', '-f', 'null', '-'])
        except (OSError, subprocess.SubprocessError) as e:
            return bad(f'cannot decode: {e}')
        if dec.returncode != 0 or dec.stderr.strip():
            return bad(f'decode failed: {dec.stderr.strip() or "ffmpeg exit " + str(dec.returncode)}')
        return ValidationResult(cue.filename, True, duration)


def validate_discovery(d: Discovery, validator: Validator) -> tuple[Discovery | None, tuple[ValidationResult, ...]]:
    """Validate every cue. Returns (activatable discovery or None, all results).

    One bad file invalidates the whole candidate: no partial setlist is activated.
    """
    results = tuple(validator.validate(c) for c in d.cues)
    if not all(r.ok for r in results):
        return None, results
    cues = tuple(replace(c, duration=r.duration) for c, r in zip(d.cues, results))
    return replace(d, cues=cues), results
