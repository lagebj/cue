"""python3 -m cue.display.replay --out PATH [--fixtures DIR] [--hold SECONDS] STEP...

A controlled stand-in for the Cue status publisher, for display bring-up without the appliance running (runbook,
docs/DISPLAY-HARDWARE-VALIDATION.md). It writes fixtures from tests/fixtures/status to ITS OWN file (never the
production file) with a fresh random application instance, an increasing `seq` and the current monotonic time, four
times a second, exactly like the real publisher, so the adapter's same-host freshness check applies unchanged.
It is a test source; the adapter never re-stamps anything.

STEP is a fixture name (state_ready, state_playing, ...) held for --hold seconds, or one of
  @silent:N   stop publishing for N seconds (the file goes stale)       @remove:N   delete the file for N seconds
  @garbage:N  write a malformed file for N seconds                      @newinstance  continue with a new instance
"""
import argparse
import json
import os
import secrets
import sys
import time

FIXTURES = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', '..', 'tests', 'fixtures', 'status')
PRODUCTION_DIR = '/run/cue'


def write_atomic(path: str, data: bytes) -> None:
    tmp = path + '.tmp'
    with open(tmp, 'wb') as f:
        f.write(data)
    os.replace(tmp, path)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog='cue.display.replay')
    ap.add_argument('--out', required=True, help='file to write (must not be in /run/cue)')
    ap.add_argument('--fixtures', default=FIXTURES)
    ap.add_argument('--hold', type=float, default=5.0)
    ap.add_argument('--rate', type=float, default=4.0, help='messages per second (the real publisher: 4)')
    ap.add_argument('--loop', action='store_true')
    ap.add_argument('steps', nargs='+')
    args = ap.parse_args(argv)
    out = os.path.abspath(args.out)
    if os.path.dirname(out) == PRODUCTION_DIR or out.startswith(PRODUCTION_DIR + '/'):
        print('refusing to write into /run/cue: that is the real Cue status', file=sys.stderr)
        return 2
    fixtures = {}
    for step in args.steps:
        if not step.startswith('@'):
            try:
                with open(os.path.join(args.fixtures, step + '.json'), encoding='utf-8') as f:
                    fixtures[step] = json.load(f)
            except (OSError, ValueError) as e:
                print(f'cannot load fixture {step}: {e}', file=sys.stderr)
                return 2
    instance, seq = secrets.token_hex(16), 0
    period = 1.0 / args.rate
    try:
        while True:
            for step in args.steps:
                name, _, arg = step.partition(':')
                seconds = float(arg) if arg else args.hold
                end = time.monotonic() + seconds
                if name == '@newinstance':
                    instance, seq = secrets.token_hex(16), 0
                    continue
                if name == '@remove':
                    try:
                        os.unlink(out)
                    except FileNotFoundError:
                        pass
                while time.monotonic() < end:
                    if name == '@garbage':
                        write_atomic(out, b'{"schema": "cue.status", garbage')
                    elif name not in ('@silent', '@remove'):
                        seq += 1
                        msg = json.loads(json.dumps(fixtures[step]))
                        msg['app']['instance'], msg['seq'], msg['mono'] = instance, seq, time.monotonic()
                        write_atomic(out, json.dumps(msg, ensure_ascii=True).encode('ascii'))
                    time.sleep(period)
            if not args.loop:
                return 0
    except KeyboardInterrupt:
        return 0


if __name__ == '__main__':
    sys.exit(main())
