"""Operator-arming and scratch-storage rules for anything that can make a sound or write a result.

No command here sounds an output by itself: a real device needs an explicit target, an explicit `--operator-armed`, an interactive
terminal and a typed confirmation for EVERY sounding step.

Results go ONLY into a scratch root the operator created for this run and named explicitly (`--scratch-root`). Containment is decided on
the RESOLVED path (symbolic links are followed before the check), never on the text of the path; protected system and Cue-managed
locations are refused after resolution too; an existing file or link is never overwritten; writes are exclusive and never follow a
final link. Destinations are validated before anything sounds or any expensive computation starts.
"""
import os
import sys

FORBIDDEN_PREFIXES = ('/var/lib/cue', '/etc', '/opt/cue', '/srv', '/media', '/mnt', '/run/cue', '/boot', '/usr', '/var/log/cue',
                      '/bin', '/sbin', '/lib', '/proc', '/sys', '/dev')
MAX_RESULT_BYTES = 64 * 1024 * 1024        # experimental bound on one written result
FREE_SPACE_MARGIN_BYTES = 256 * 1024 * 1024

SAFETY_TEXT = """\
SAFETY BEFORE ANY SOUND
  * Disconnect or mute the FOH / PA feed and any recording rig from the interface outputs.
  * Set the monitor and headphone level to MINIMUM, then raise it slowly while the first signal plays.
  * Every test signal is quiet and bounded: -40 dBFS by default and NEVER above -20 dBFS at any output channel (checked after gain; a
    signal above it is refused, never clipped). The tool prints the intended total sounding time before you confirm.
  * Stop the Cue service yourself first if it holds the device (see the runbook); this tool will not.
  * To abort: press Ctrl-C at any time; the stream is dropped and closed.
"""


class Refused(Exception):
    pass


def _forbidden(real: str):
    return next((f for f in FORBIDDEN_PREFIXES if real == f or real.startswith(f + os.sep)), None)


def resolve_root(root) -> str:
    """The real path of the operator's scratch directory. It must already exist (the operator creates it, see the runbook), be a
    directory owned by the current user, be writable, and not resolve into a protected location."""
    if not isinstance(root, str) or not root:
        raise Refused('no scratch root was named: create a directory for this run and pass it as --scratch-root')
    real = os.path.realpath(root)
    f = _forbidden(real)
    if f:
        raise Refused(f'scratch root {root} resolves to {real}, inside {f}: results never go to Cue-managed storage or system paths')
    if real in ('/', os.path.realpath(os.path.expanduser('~'))):
        raise Refused(f'scratch root {real} is too broad: create a dedicated directory for this run')
    if not os.path.isdir(real):
        raise Refused(f'scratch root {root} is not an existing directory (create it first)')
    if os.stat(real).st_uid != os.geteuid():
        raise Refused(f'scratch root {real} is not owned by the current user')
    if not os.access(real, os.W_OK | os.X_OK):
        raise Refused(f'scratch root {real} is not writable')
    return real


def check_scratch(path: str, root: str) -> str:
    """The real destination for a NEW file `path` inside the scratch `root`. Refuses: a destination outside the root once symbolic
    links are resolved, a protected destination, and anything that already exists (a file, a directory or even a dangling link)."""
    real_root = resolve_root(root)
    if not isinstance(path, str) or not path:
        raise Refused('no output path')
    name = os.path.basename(path)
    if name in ('', '.', '..'):
        raise Refused(f'{path!r} does not name a file')
    parent = os.path.realpath(os.path.dirname(os.path.abspath(path)))
    f = _forbidden(parent)
    if f:
        raise Refused(f'{path} resolves into {f}: results go to scratch space only')
    if os.path.commonpath([real_root, parent]) != real_root:
        raise Refused(f'{path} resolves to {parent}, outside the scratch root {real_root}')
    if not os.path.isdir(parent) or not os.access(parent, os.W_OK):
        raise Refused(f'{parent} is not a writable directory')
    dest = os.path.join(parent, name)
    if os.path.lexists(dest):
        raise Refused(f'{dest} exists: results are never overwritten')
    return dest


def check_existing(path: str, root: str) -> str:
    """The real path of an EXISTING input file (a capture, an expectation, a mapping record) that must live inside the scratch root."""
    real_root = resolve_root(root)
    real = os.path.realpath(path) if isinstance(path, str) and path else ''
    if not real or os.path.commonpath([real_root, real]) != real_root:
        raise Refused(f'{path} is not inside the scratch root {real_root} (after resolving links)')
    if not os.path.isfile(real):
        raise Refused(f'{real} is not a regular file')
    return real


def write_exclusive(dest: str, text: str, root: str) -> str:
    """Create `dest` (re-validated) exclusively, refusing a final symbolic link, and write `text`. Never overwrites."""
    data = text.encode('utf-8')
    if len(data) > MAX_RESULT_BYTES:
        raise Refused(f'result of {len(data)} bytes exceeds the experimental bound of {MAX_RESULT_BYTES} bytes')
    real = check_scratch(dest, root)
    fd = os.open(real, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, 'O_NOFOLLOW', 0), 0o600)
    with os.fdopen(fd, 'wb') as f:
        f.write(data)
    return real


def check_free_space(root: str, needed_bytes: int) -> dict:
    """Refuse a long recording the scratch volume cannot hold (plus a fixed margin). Returns the figures."""
    real_root = resolve_root(root)
    st = os.statvfs(real_root)
    free = st.f_bavail * st.f_frsize
    need = int(needed_bytes) + FREE_SPACE_MARGIN_BYTES
    if free < need:
        raise Refused(f'the scratch volume has {free // 2**20} MiB free; {need // 2**20} MiB are needed (recording plus margin)')
    return {'free_bytes': free, 'needed_bytes': int(needed_bytes), 'margin_bytes': FREE_SPACE_MARGIN_BYTES}


def require_arming(armed: bool, target: str) -> None:
    """Only a real device needs arming; `null` makes no sound by definition."""
    if target == 'null':
        return
    if not armed:
        raise Refused('this would sound a real output: add --operator-armed (and read the safety text first)')
    if not (sys.stdin.isatty() and sys.stdout.isatty()):
        raise Refused('a real output needs an interactive terminal: it is never started from a script, service or pipe')


def confirm_each(prompt: str, input_fn=None) -> bool:
    """A typed word for EVERY sounding step. Anything but exactly SOUND declines."""
    input_fn = input_fn or input                 # looked up at call time
    return input_fn(f'{prompt} -- type SOUND to play this step, anything else skips: ').strip() == 'SOUND'


ATTEST_WORD = 'SETTINGS UNCHANGED'


def attest_settings(note: str, input_fn=None) -> bool:
    """The hardware mixer, monitor and phones switches cannot be read by this tool. Before a real two-bus run the operator is shown what
    was recorded and must type the exact phrase to attest that those settings are STILL in force. Anything else declines."""
    input_fn = input_fn or input
    print(f'The mapping observation was made with these hardware mixer / monitor settings:\n    {note}', file=sys.stderr)
    return input_fn(f'ATTEST: type {ATTEST_WORD} if every one of them is still exactly so (this tool cannot check): ').strip() == ATTEST_WORD
