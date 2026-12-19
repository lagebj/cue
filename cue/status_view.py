"""Standalone, read-only terminal dashboard for the published operational state.

    python3 -m cue.status_view [--file /run/cue/status.json] [--once]

It reads one file and draws it. It never creates the application, opens an audio device or controller, mounts
storage, takes the cache lock or sends any command, and it imports nothing but cue.presentation, so it is safe
to run next to a playing appliance and cannot change playback. It starts before or after Cue and reconnects by
itself. The same contract is meant for a future USB display (docs/DISPLAY.md).
"""
import argparse
import os
import sys
import time
import unicodedata

from .presentation import ACTIVE_STATES, ATTENTION, LIVE, MAX_BYTES, NOT_READY, READY, StatusLink, View, setlist_status

DEFAULT_FILE = '/run/cue/status.json'
_COLORS = {READY: '32', ATTENTION: '33', NOT_READY: '31;1'}   # green, amber, red


def clean(v, limit: int = 200) -> str:
    """Text safe for a terminal: control, format and line/paragraph separator characters (ESC, CSI, newlines,
    bidi marks, U+2028) become '?'."""
    s = ''.join('?' if unicodedata.category(c) in ('Zl', 'Zp') or unicodedata.category(c)[0] == 'C' else c for c in str(v))
    return s if len(s) <= limit else s[:limit - 1] + '…'


def _t(seconds) -> str:
    if seconds is None:
        return '-:--'
    s = int(round(seconds))
    return f'{s // 60}:{s % 60:02d}'


def _size(n) -> str:
    if n is None:
        return 'unknown'
    return f'{n / 2**30:.1f} GiB' if n >= 2**30 else f'{n / 2**20:.1f} MiB'


def read_status(path: str) -> bytes | None:
    """The file's bytes (at most MAX_BYTES + 1, so an oversized file is detected, never slurped); None if absent."""
    try:
        with open(path, 'rb') as f:
            return f.read(MAX_BYTES + 1)
    except (FileNotFoundError, NotADirectoryError):
        return None


def poll(link: StatusLink, path: str) -> View:
    try:
        return link.update(read_status(path))
    except OSError as e:
        return link.unreadable(f'cannot read {path}: {e.strerror or e}')


def render(view: View, width: int = 80, color: bool = False) -> list[str]:
    def paint(text, code):
        return f'\x1b[{code}m{text}\x1b[0m' if color else text

    a, p = view.assessment, view.payload
    lines = [paint(f' CUE  |  {a.headline}', _COLORS[a.level]), '']
    stale = view.link != LIVE
    if p is None:
        lines += [f' {clean(i.text)}' for i in a.issues]
        return [l[:width + 40] for l in lines]
    if stale:
        lines += [f' {clean(view.note)}' if view.note else '', ' Last known state (NOT current; do not rely on it):', '']
    pb, sl, imp, au, co, st = (p[k] for k in ('playback', 'setlist', 'import', 'audio', 'controller', 'storage'))
    state = pb['state']
    if pb.get('position'):
        tag = ' (armed)' if pb.get('armed') else ' (last played; set complete)' if state == 'complete' else ''
        lines.append(f" Cue {pb['position']}/{pb.get('total')}  {clean(pb.get('filename'))}{tag}")
    else:
        lines.append(' No cue')
    lines.append(f"   previous: {clean(pb.get('previous_filename') or '-')}    next: {clean(pb.get('next_filename') or '-')}")
    lines.append(f' Engine: {state.upper()}' + (f" (session {pb['session']})" if pb.get('session') is not None else ''))
    if state in ACTIVE_STATES or pb.get('progress') is not None:
        frac = pb.get('progress') or 0.0
        n = max(10, min(40, width - 40))
        bar = '#' * int(frac * n) + '-' * (n - int(frac * n))
        lines.append(f" [{bar}] {int(frac * 100):3d}%  elapsed {_t(pb.get('elapsed'))}  remaining {_t(pb.get('remaining'))}  (estimate)")
    if pb.get('error'):
        lines.append(f" ERROR: {clean(pb['error'])}")
    go = pb.get('go') or {}
    lines.append(' GO: ' + ('available' if go.get('available') else f"not available ({clean(go.get('reason'))})"))
    lines.append('')
    lines.append(f" Setlist: {sl.get('cues')} cues, {clean(sl.get('origin'))}, id {clean((sl.get('id') or '-')[:12])}, "
                 f"previous generation: {'yes' if sl.get('previous_available') else 'no'}")
    lines += [f'   {clean(t)}' for t in setlist_status(p)]
    istate = imp.get('state')
    line = f' Import: {clean(istate)}'
    if imp.get('progress') is not None:
        line += f" {int(imp['progress'] * 100)}%"
    if imp.get('current'):
        line += f" ({clean(imp['current'])})"
    if imp.get('pending'):
        line += '  PENDING activation'
    lines.append(line)
    out = imp.get('last_outcome')
    if out:
        kept = ' - previous setlist STILL ACTIVE' if (not out.get('ok') and out.get('previous_setlist_retained')) else ''
        lines.append(f"   last import: {clean(out.get('result')).upper()}{kept}" + (f": {clean(out.get('detail'))}" if out.get('detail') else ''))
    lines.append(f" Audio: {clean(au.get('state'))}" + (f": {clean(au.get('detail'))}" if au.get('detail') else ''))
    if co.get('configured'):
        lines.append(f" Controller: {clean(co.get('state'))}" + (f" ({clean(co.get('device'))})" if co.get('device') else '')
                     + (f": {clean(co.get('detail'))}" if co.get('detail') else '')
                     + (f"; last {clean(co['last_command'])}" + ('' if co.get('last_accepted') else ' (ignored)') if co.get('last_command') else ''))
    else:
        lines.append(' Controller: not configured')
    if st.get('known'):
        lines.append(f" Storage: cache {_size(st.get('cache_usage_bytes'))} of {_size(st.get('cache_capacity_bytes'))}, "
                     f"free {_size(st.get('free_bytes'))}")
    shown = [i for i in a.issues if i.severity != 'info' or view.link == LIVE]
    if shown and view.link == LIVE:
        lines += ['', ' Attention:']
        lines += [f"  {'!' if i.severity == 'blocking' else '*' if i.severity == 'warning' else '-'} {clean(i.area)}: {clean(i.text)}"
                  for i in shown]
    app = p['app']
    lines += ['', f" link: {view.link}" + (f" ({clean(view.note)})" if view.note and not stale else '')
              + f" | instance {clean(app['instance'][:8])} seq {p['seq']} | cue {clean(app.get('version'))} | lifecycle {app['lifecycle']}"]
    return lines


def safe_render(view: View, width: int = 80, color: bool = False) -> list[str]:
    """render() that can never take the dashboard down: decoding already validates the message, and anything
    that still fails to draw is shown as an invalid status instead of an exception."""
    try:
        return render(view, width, color)
    except Exception as e:     # defence in depth; a drawing bug must not look like READY or end the process
        return [' CUE  |  INVALID STATUS', '', f' cannot display this status ({type(e).__name__})']


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog='cue.status_view', description='Read-only terminal view of the Cue status file')
    ap.add_argument('--file', default=DEFAULT_FILE, help=f'status file (default {DEFAULT_FILE}, the appliance location)')
    ap.add_argument('--once', action='store_true',
                    help='print one plain-text snapshot and exit: 0 if fresh and compatible, 3 otherwise')
    ap.add_argument('--interval', type=float, default=0.25, help='refresh interval in seconds (default 0.25)')
    ap.add_argument('--no-color', action='store_true')
    args = ap.parse_args(argv)
    link = StatusLink()
    if args.once:
        view = poll(link, args.file)
        lines = safe_render(view, 80, False)
        print('\n'.join(lines))
        return 0 if view.link == LIVE and not lines[0].endswith('INVALID STATUS') else 3
    tty = sys.stdout.isatty()
    color = tty and not args.no_color and 'NO_COLOR' not in os.environ
    last = None
    try:
        if tty:
            sys.stdout.write('\x1b[?1049h\x1b[?25l')   # alternate screen, hide cursor
        while True:
            view = poll(link, args.file)
            width = os.get_terminal_size().columns if tty else 80
            lines = safe_render(view, width, color)
            if tty:
                sys.stdout.write('\x1b[H\x1b[J' + '\n'.join(lines) + '\n')
                sys.stdout.flush()
            elif (key := [l for l in lines if not l.startswith(' link:')]) != last:
                last = key                              # non-TTY (pipe, log): print only when something changed
                print('\n'.join(lines) + '\n', flush=True)
            time.sleep(max(0.05, args.interval))
    except KeyboardInterrupt:
        return 0
    finally:
        if tty:
            sys.stdout.write('\x1b[?25h\x1b[?1049l')
            sys.stdout.flush()


if __name__ == '__main__':
    sys.exit(main())
