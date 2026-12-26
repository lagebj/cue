"""mpv playback adapter using JSON IPC.

One mpv process per playback session: the process, its IPC socket and its
events can never be confused with another session's. For each session the
adapter emits `started` at most once and exactly one terminal event
(`ended`, `stopped` or `error`) via on_event(event, session, detail), and only
after the mpv process has been reaped. The adapter never decides what happens
next; the cue engine does.
"""
import json
import logging
import os
import shutil
import socket
import subprocess
import tempfile
import threading
import time

from . import logs
from .config import AudioConfig
from .normalization import MAX_GAIN_DB, is_number

L = logging.INFO


class PlaybackError(Exception):
    pass


class _Session:
    def __init__(self, session: int, path: str, proc, sock_path: str, log_path: str):
        self.session, self.path, self.proc = session, path, proc
        self.sock_path, self.log_path = sock_path, log_path
        self.sock: socket.socket | None = None
        self.lock = threading.Lock()
        self.stop_requested = False
        self.failure: str | None = None     # set when playback is aborted because its output vanished
        self.interface: str | None = None   # auto-selected USB interface this session plays through
        self.device: str | None = None
        self.watchdog: threading.Timer | None = None
        self.thread: threading.Thread | None = None


def _msg(obj: dict) -> bytes:
    return json.dumps(obj).encode() + b'\n'


class MpvPlayer:
    def __init__(self, audio: AudioConfig, on_event, start_timeout: float = 5.0,
                 stop_timeout: float = 3.0, mpv: str = 'mpv', resolver=None):
        self.audio, self.on_event, self.mpv, self.resolver = audio, on_event, mpv, resolver
        self.start_timeout, self.stop_timeout = start_timeout, stop_timeout
        self._lock = threading.Lock()
        self._active: _Session | None = None
        self._closed = False
        self._dir = tempfile.mkdtemp(prefix='cue-', dir=os.environ.get('XDG_RUNTIME_DIR') or None)
        os.chmod(self._dir, 0o700)

    # -- public API (non-blocking) -------------------------------------------------
    def play(self, session: int, path: str, gain_db: float = 0.0) -> None:
        """Start one session. `gain_db` is the attenuation pinned to THIS session (ADR 0022): zero or negative,
        fixed in the mpv command line for the life of the process, so it can never carry over to another cue.
        Zero (the default and the legacy behaviour) adds nothing to the command line."""
        if not is_number(gain_db) or not MAX_GAIN_DB <= gain_db <= 0:
            raise PlaybackError(f'refusing gain {gain_db!r}: attenuation only, between {MAX_GAIN_DB:g} and 0 dB')
        with self._lock:
            if self._closed:
                raise PlaybackError('player is closed')
            if self._active is not None:
                raise PlaybackError(f'session {self._active.session} still active')
            device = interface = None
            if self.resolver is not None and self.audio.backend == 'alsa':
                st = self.resolver.resolve()   # resolved again at start: never a stale or default target
                if st.state != 'ready':
                    raise PlaybackError(f'audio output {st.state}: {st.detail}')
                device, interface = st.device, st.interface
            sock_path = os.path.join(self._dir, f'mpv-{session}.sock')
            log_path = os.path.join(self._dir, f'mpv-{session}.log')
            try:
                with open(log_path, 'wb') as log:
                    proc = subprocess.Popen(self._argv(sock_path, device, gain_db), stdin=subprocess.DEVNULL,
                                            stdout=subprocess.DEVNULL, stderr=log)
            except OSError as e:
                raise PlaybackError(f'cannot start mpv: {e.strerror or e}')
            s = _Session(session, path, proc, sock_path, log_path)
            s.interface, s.device = interface, device
            s.thread = threading.Thread(target=self._run, args=(s,), name=f'mpv-{session}', daemon=True)
            self._active = s
        logs.event(L, 'playback_process_started', session=session, pid=proc.pid, file=os.path.basename(path))
        s.thread.start()

    def stop(self, session: int) -> None:
        with self._lock:
            s = self._active
        if s is not None and s.session == session:
            self._request_stop(s)

    def audio_changed(self, status) -> None:
        """Called by the audio monitor. If the active session plays through an auto-selected interface that is
        no longer connected, stop it and report an error (the cue is retained; nothing resumes). Another USB audio device
        appearing does not interrupt a session whose own interface is still connected."""
        with self._lock:
            s = self._active
        if s is None or s.interface is None or s.failure:
            return
        if s.interface not in status.interfaces:
            s.failure = f'audio interface {s.interface} lost'
            logs.event(logging.ERROR, 'audio_interface_lost', session=s.session, interface=s.interface)
            self._request_stop(s)

    def close(self) -> None:
        with self._lock:
            self._closed = True
            s = self._active
        if s is not None:
            self._request_stop(s)
            s.thread.join(self.stop_timeout + 5)
            if s.thread.is_alive():
                logs.event(logging.ERROR, 'playback_cleanup_failed', session=s.session, reason='thread did not finish')
        shutil.rmtree(self._dir, ignore_errors=True)  # directory created by and owned by this player

    # -- internals -----------------------------------------------------------------
    def _argv(self, sock_path: str, device: str | None = None, gain_db: float = 0.0) -> list[str]:
        a = [self.mpv, '--no-config', '--idle=yes', '--no-video', '--no-terminal', '--msg-level=all=error',
             '--no-input-default-bindings', '--no-osc', '--audio-display=no', '--loop-file=no',
             '--loop-playlist=no', '--keep-open=no', '--pause=no', '--audio-fallback-to-null=no',
             # fixed output level (ADR 0003): unity gain, no loudness processing; level is set externally
             '--volume=100', '--volume-max=100', '--mute=no', '--replaygain=no', '--audio-normalize-downmix=no',
             f'--input-ipc-server={sock_path}']
        if gain_db < 0:
            # opt-in attenuation only (ADR 0022): one software gain for both channels, applied by mpv itself;
            # no filter, no limiter, no ReplayGain. Absent for every unity cue.
            a.append(f'--volume-gain={gain_db:.2f}')
        if self.audio.backend == 'alsa':
            dev = device or self.audio.device
            a += ['--ao=alsa', '--audio-device=' + (dev if dev.startswith('alsa/') else 'alsa/' + dev)]
        else:
            a += ['--ao=null']
        if self.audio.sample_rate:
            a.append(f'--audio-samplerate={self.audio.sample_rate}')
        if self.audio.channels:
            a.append(f'--audio-channels={self.audio.channels}')
        return a

    def _request_stop(self, s: _Session) -> None:
        with s.lock:
            if s.stop_requested:
                return
            s.stop_requested = True
            self._send(s, {'command': ['quit']})
            s.watchdog = threading.Timer(self.stop_timeout, self._kill, args=(s,))
            s.watchdog.daemon = True
            s.watchdog.start()

    @staticmethod
    def _send(s: _Session, obj: dict) -> bool:
        if s.sock is None:
            return False
        try:
            s.sock.sendall(_msg(obj))
            return True
        except OSError:
            return False

    @staticmethod
    def _kill(s: _Session) -> None:
        if s.proc.poll() is None:
            logs.event(logging.WARNING, 'playback_process_kill', session=s.session, reason='stop timeout')
            s.proc.kill()

    def _run(self, s: _Session) -> None:
        try:
            event, detail = self._drive(s)
        except Exception as e:  # defensive: the lifecycle must always terminate
            event, detail = 'error', f'adapter failure: {e!r}'
        dead, tail = self._reap(s)
        if s.failure and dead:
            event, detail = 'error', s.failure
        elif s.stop_requested and event in ('ended', 'error', 'stopped') and dead:
            event, detail = 'stopped', None
        elif not dead:
            event, detail = 'error', 'mpv could not be terminated'
        elif event == 'error' and tail:
            detail = f'{detail}; mpv: {tail}'
        with self._lock:
            if self._active is s:
                self._active = None
        logs.event(logging.INFO if event != 'error' else logging.ERROR, 'playback_finished',
                   session=s.session, result=event, detail=detail)
        self._emit(event, s.session, detail)

    def _emit(self, event: str, session: int, detail: str | None) -> None:
        try:
            self.on_event(event, session, detail)
        except Exception:
            logging.getLogger('cue').exception('playback event handler failed')

    def _drive(self, s: _Session) -> tuple[str, str | None]:
        deadline = time.monotonic() + self.start_timeout
        while True:  # connect to the IPC socket
            if s.stop_requested:
                return 'stopped', None
            rc = s.proc.poll()
            if rc is not None:
                return 'error', f'mpv exited before IPC was available (exit {rc})'
            if time.monotonic() > deadline:
                return 'error', 'timed out waiting for mpv IPC'
            sock = socket.socket(socket.AF_UNIX)
            try:
                sock.connect(s.sock_path)
                break
            except OSError:
                sock.close()
                time.sleep(0.01)
        with s.lock:
            s.sock = sock
            if s.stop_requested:
                self._send(s, {'command': ['quit']})
        if s.stop_requested:
            return 'stopped', None
        if not self._send(s, {'command': ['loadfile', s.path, 'replace'], 'request_id': 100}):
            return 'error', 'IPC connection lost before load'
        self._send(s, {'command': ['observe_property', 1, 'current-ao']})
        started = restart = ao = False
        buf = b''
        while True:
            if not started:
                left = deadline - time.monotonic()
                if left <= 0:
                    return 'error', 'timed out waiting for playback start'
                sock.settimeout(left)
            else:
                sock.settimeout(None)
            try:
                chunk = sock.recv(65536)
            except socket.timeout:
                return 'error', 'timed out waiting for playback start'
            except OSError as e:
                chunk = b''
                if not s.stop_requested:
                    return 'error', f'IPC connection lost: {e}'
            if not chunk:
                rc = s.proc.poll()
                if s.stop_requested:
                    return 'stopped', None
                return 'error', f'mpv terminated unexpectedly' + (f' (exit {rc})' if rc is not None else '')
            buf += chunk
            while b'\n' in buf:
                line, buf = buf.split(b'\n', 1)
                try:
                    msg = json.loads(line)
                except ValueError:
                    continue
                ev = msg.get('event')
                if ev == 'playback-restart':
                    restart = True
                elif ev == 'property-change' and msg.get('name') == 'current-ao' and msg.get('data'):
                    ao = True
                elif msg.get('request_id') == 100 and msg.get('error') != 'success':
                    return 'error', f'mpv rejected load: {msg.get("error")}'
                if restart and ao and not started:
                    # an audio output exists and playback began; events are ordered, so this
                    # cannot be confused with a failed output (restart without current-ao)
                    started = True
                    self._emit('started', s.session, None)
                if ev == 'end-file':
                    reason = msg.get('reason')
                    if reason == 'eof':
                        if started:
                            return 'ended', None
                        return 'error', 'playback ended without a confirmed audio output'
                    if reason == 'error':
                        return 'error', msg.get('file_error') or 'mpv reported a playback error'
                    if s.stop_requested:
                        return 'stopped', None
                    return 'error', f'unexpected end-file reason: {reason}'

    def _reap(self, s: _Session) -> tuple[bool, str]:
        """Terminate and release everything owned by the session. Returns (process dead, stderr tail)."""
        if s.watchdog:
            s.watchdog.cancel()
        with s.lock:
            sent = self._send(s, {'command': ['quit']})
            if s.sock:
                try:
                    s.sock.close()
                except OSError:
                    pass
        try:
            if not sent and s.proc.poll() is None:
                s.proc.terminate()
            try:
                s.proc.wait(self.stop_timeout)
            except subprocess.TimeoutExpired:
                s.proc.kill()
                s.proc.wait(2)
        except (subprocess.TimeoutExpired, OSError) as e:
            logs.event(logging.ERROR, 'playback_cleanup_failed', session=s.session, reason=str(e))
        tail = ''
        try:
            with open(s.log_path, 'rb') as f:
                tail = ' | '.join(f.read()[-400:].decode(errors='replace').strip().splitlines()[-3:])
        except OSError:
            pass
        for p in (s.sock_path, s.log_path):
            try:
                os.unlink(p)
            except FileNotFoundError:
                pass
            except OSError as e:
                logs.event(logging.ERROR, 'playback_cleanup_failed', session=s.session, path=p, reason=str(e))
        return s.proc.poll() is not None, tail
