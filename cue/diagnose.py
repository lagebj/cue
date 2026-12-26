"""`python3 -m cue --config PATH --diagnose`: a read-only summary of the chain a rehearsal depends on.

It never creates the application, never opens an audio device, never grabs or reads a controller, never mounts
anything and never takes the cache lock, so it is safe to run while the service is playing. It reports what the
software can see; it cannot prove that sound reaches a speaker.
"""
import os
import sys

from .audio import AudioResolver, discover_usb_interfaces
from .cache import CacheError, CacheStore
from .hid import EvdevSource, matches
from .normalization import decide


def report(cfg, version: str, out=sys.stdout, proc: str = '/proc/asound', sys_sound: str = '/sys/class/sound',
           source=None) -> None:
    def say(line: str = '') -> None:
        print(line, file=out)

    say(f'cue {version}  (running as uid {os.getuid()})')
    say(f'config: audio backend={cfg.audio.backend} selection={cfg.audio.selection} source_mode={cfg.source_mode}')

    # -- audio
    st = AudioResolver(cfg.audio, proc, sys_sound).resolve()
    say(f'audio: {st.state}: {st.detail}')
    if cfg.audio.backend == 'alsa':
        for i in discover_usb_interfaces(proc, sys_sound):
            say(f'  USB interface {i.card_id} (usb {i.usb_id or "?"}, card {i.card}) -> {i.target}')
        say('  note: "ready" is discovery only; it does not prove the device opens, accepts 48 kHz stereo or sounds.')

    # -- controller
    if cfg.controller is None or not cfg.controller.enabled:
        say('controller: disabled')
    else:
        ident = cfg.controller.device.describe()
        try:
            found = [d for d in (source or EvdevSource()).candidates() if matches(cfg.controller.device, d)]
        except Exception as e:  # a sysfs problem must not hide the other sections
            found = None
            say(f'controller: cannot list input devices: {e}')
        if found is not None:
            if not found:
                say(f'controller: no matching device ({ident})')
            else:
                s = '' if len(found) == 1 else 's'
                say(f'controller: {len(found)} matching device{s} ({ident})'
                    + ('' if len(found) == 1 else '  AMBIGUOUS: Cue will not read any until one node is selected'
                       ' (controller.device.interface)'))
                for d in found:
                    say(f'  {d.path}  "{d.name}"  phys {d.phys or "-"}')

    # -- level policy (ADR 0022): read only; nothing is measured here
    pol = cfg.normalization
    if not pol.enabled:
        say('level policy: disabled (unity gain; nothing is measured)')
    else:
        say(f'level policy: ENABLED target {pol.target_lufs:g} LUFS, true-peak ceiling {pol.true_peak_ceiling_dbtp:g} '
            f'dBTP, attenuation only, revision {pol.revision}'
            + (f', {len(pol.bypass)} bypassed' if pol.bypass else ''))

    # -- cache (read only: no lock, no recovery)
    if cfg.source_mode == 'directory':
        say('cache: not used (source_mode directory)')
        return
    store = CacheStore(cfg.cache.directory, cfg.cache, cfg.supported_formats)
    try:
        state = store.peek_state()
    except CacheError as e:
        say(f'cache: unreadable: {e}')
        return
    if not os.path.isdir(store.root):
        say(f'cache: no state ({store.root} does not exist)')
        return
    if state.active is None:
        say('cache: no state (no active setlist)')
    else:
        prev = f', previous {state.previous[:12]}' if state.previous else ''
        say(f'cache: active {state.active[:12]}{prev}, seq {state.seq}')
    try:
        free = os.statvfs(store.root)
        say(f'  free space: {free.f_bavail * free.f_frsize / 2**30:.1f} GiB')
    except OSError:
        pass
    if pol.enabled and state.active:
        try:
            man = store.read_manifest(state.active)
        except CacheError as e:
            say(f'  level policy: active manifest unreadable: {e}')
            return
        say('  stored gains of the active setlist (from stored measurements only; the running service decides):')
        for f in man.files[:64]:
            d = decide(f.name, store.measurements.peek(f.sha256), pol)
            if d.state.value in ('applied', 'unity'):
                say(f'    {f.name}: {d.state.value} {d.gain_db:+.2f} dB  ({d.lufs:g} LUFS, {d.true_peak_dbtp:g} dBTP)')
            else:
                say(f'    {f.name}: {d.state.value}' + (f' ({d.reason})' if d.reason else ''))
        if len(man.files) > 64:
            say(f'    ... and {len(man.files) - 64} more')
