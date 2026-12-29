"""Operator-arming and scratch-path rules for anything that can make a sound or write a result.

No command here sounds an output by itself: a real device needs an explicit target, an explicit `--operator-armed`, an interactive
terminal and a typed confirmation for EVERY sounding step. Results are written only to scratch space, never into Cue's managed
storage, and never over an existing file.
"""
import os
import sys

FORBIDDEN_PREFIXES = ('/var/lib/cue', '/etc', '/opt/cue', '/srv', '/media', '/mnt', '/run/cue', '/boot', '/usr', '/var/log/cue')

SAFETY_TEXT = """\
SAFETY BEFORE ANY SOUND
  * Disconnect or mute the FOH / PA feed and any recording rig from the interface outputs.
  * Set the monitor and headphone level to MINIMUM, then raise it slowly while the first signal plays.
  * The signals are short (about 1 to 3 s) and quiet (-40 dBFS by default, never above -20 dBFS).
  * Stop the Cue service yourself first if it holds the device (see the runbook); this tool will not.
  * To abort: press Ctrl-C at any time; the stream is dropped and closed.
"""


class Refused(Exception):
    pass


def check_scratch(path: str) -> str:
    p = os.path.abspath(path)
    for f in FORBIDDEN_PREFIXES:
        if p == f or p.startswith(f + os.sep):
            raise Refused(f'{p} is inside {f}: results go to scratch space only, never Cue-managed storage or system paths')
    if os.path.exists(p):
        raise Refused(f'{p} exists: results are never overwritten')
    parent = os.path.dirname(p) or '.'
    if not os.path.isdir(parent) or not os.access(parent, os.W_OK):
        raise Refused(f'{parent} is not a writable directory')
    return p


def require_arming(armed: bool, target: str) -> None:
    """Only a real device needs arming; `null` makes no sound by definition."""
    if target == 'null':
        return
    if not armed:
        raise Refused('this would sound a real output: add --operator-armed (and read the safety text first)')
    if not (sys.stdin.isatty() and sys.stdout.isatty()):
        raise Refused('a real output needs an interactive terminal: it is never started from a script, service or pipe')


def confirm_each(prompt: str, input_fn=input) -> bool:
    """A typed word for EVERY sounding step. Anything but exactly SOUND declines."""
    return input_fn(f'{prompt} -- type SOUND to play this step, anything else skips: ').strip() == 'SOUND'
