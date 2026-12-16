"""Diagnostics for choosing and mapping a controller: `python3 -m cue.hid_diag list|watch PATH`.

Read-only and independent of the application: it never creates a CueApp, never issues a cue command and never
plays audio. `list` needs no privileges (sysfs); `watch` needs read access to the one event device you name.
"""
import argparse
import sys

from .hid import EV_KEY, EvdevSource


def _name(code: int) -> str:
    from evdev import ecodes
    n = ecodes.KEY.get(code) or ecodes.BTN.get(code) or f'code {code}'
    return n[0] if isinstance(n, list) else n


def list_devices(out=sys.stdout, source=None) -> int:
    devs = (source or EvdevSource()).candidates()
    if not devs:
        print('No input event devices found.', file=out)
    for d in devs:
        print(f'{d.path}\n  name: "{d.name}"\n  vendor_id: "{d.vendor:04x}"  product_id: "{d.product:04x}"\n'
              f'  phys: {d.phys or "-"}  serial(uniq): {d.uniq or "-"}', file=out)
    print('\nUse the vendor/product of YOUR controller only; run `watch` on its event path to learn the key codes.',
          file=out)
    return 0


def watch(path: str, grab: bool, out=sys.stdout, factory=None) -> int:
    import evdev
    try:
        dev = (factory or evdev.InputDevice)(path)
    except OSError as e:
        print(f'cannot open {path}: {e.strerror or e} (see docs/CONTROLLER.md, permissions)', file=sys.stderr)
        return 1
    print(f'Watching "{dev.name}" ({path}). Press each button; Ctrl-C to stop. No cue command is issued.', file=out)
    try:
        if grab:
            dev.grab()
        for e in dev.read_loop():
            if e.type == EV_KEY and e.value in (0, 1):
                print(f'{_name(e.code)} (code {e.code}) {"press" if e.value else "release"}', file=out, flush=True)
    except KeyboardInterrupt:
        pass
    except OSError as e:
        print(f'device error: {e.strerror or e}', file=sys.stderr)
        return 1
    finally:
        dev.close()
    return 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog='cue.hid_diag', description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest='cmd', required=True)
    sub.add_parser('list', help='list input devices with USB ids (no privileges needed)')
    w = sub.add_parser('watch', help='print the key names/codes one event device produces')
    w.add_argument('path', help='e.g. /dev/input/event5 or /dev/input/by-id/...-event-kbd')
    w.add_argument('--grab', action='store_true', help='keep keystrokes away from the console while watching')
    a = ap.parse_args(argv)
    return list_devices() if a.cmd == 'list' else watch(a.path, a.grab)


if __name__ == '__main__':
    sys.exit(main())
