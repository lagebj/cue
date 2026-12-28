#!/usr/bin/env python3
"""Mark an already formatted removable volume as Cue backup media (transitional, unprivileged, offline).

This tool NEVER formats, repartitions, relabels or erases anything. It writes exactly one small file, the versioned Cue
backup-media marker (`.cue-backup-media`), at the root of a volume YOU name, and only when the volume looks like a blank (or
already Cue-backup) removable volume. The appliance recognises prepared media by that marker and by its own hardware identity
checks; the marker grants no authority by itself.

Usage:   python3 cue-mark-backup-media.py VOLUME_ROOT [--dry-run] [--yes] [--allow-other-files]
  Linux:    python3 cue-mark-backup-media.py /media/$USER/CUE_BACKUP
  macOS:    python3 cue-mark-backup-media.py /Volumes/CUE_BACKUP
  Windows:  py cue-mark-backup-media.py E:\\

The volume is opened ONCE and held (a directory descriptor); the confirmation is bound to that open volume, everything is read and
written through it, and just before the write it is checked again, including that the path still names the same volume. A
volume swapped in at the same path after you confirmed is therefore refused (or, at worst, never written through the path). This
needs POSIX directory descriptors (Linux and macOS). On Windows the tool does not write; `--print-marker` prints the marker so
you can save it by hand (see docs/MEDIA-PREPARATION.md).

It refuses (exit 2, nothing written) when: the path is not the root of a mounted volume; the volume is the system volume, your
home or the working volume; the volume holds audio files (a Cue playback USB stick is never converted); it holds other files
(unless --allow-other-files, which never overrides the audio rule); the marker already exists in another form. An already valid
marker is reported and left untouched (exit 0). Existing files, including archives, are never modified or deleted.

Standard library only; it does not import Cue, so it runs on any computer with Python 3.8 or newer."""
import argparse
import datetime
import json
import os
import re
import stat
import sys
import uuid

MARKER_NAME = '.cue-backup-media'
MARKER_KIND = 'cue-backup-media'
MARKER_FORMAT = 1                       # keep equal to cue.media.model.MARKER_FORMAT (a test enforces it)
AUDIO_EXTENSIONS = ('.wav', '.flac', '.mp3')
# names an operating system creates on a fresh volume; never user content
HOUSEKEEPING = {'system volume information', '$recycle.bin', '.trashes', '.fseventsd', '.spotlight-v100', 'lost+found',
                '.ds_store', '.trash-1000', 'found.000', '._.trashes', 'desktop.ini', 'thumbs.db', '.temporaryitems'}
_UUID4 = re.compile(r'[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}')
_DATE = re.compile(r'\d{4}-\d{2}-\d{2}')
_O_DIR = getattr(os, 'O_DIRECTORY', 0)
_O_NOFOLLOW = getattr(os, 'O_NOFOLLOW', 0)


class Refused(Exception):
    pass


def supported() -> bool:
    return os.name != 'nt' and bool(_O_DIR) and os.open in os.supports_dir_fd and os.stat in os.supports_dir_fd


def encode_marker(media_uuid: str, prepared: str) -> bytes:
    return json.dumps({'format': MARKER_FORMAT, 'kind': MARKER_KIND, 'media': media_uuid, 'prepared': prepared},
                      sort_keys=True, separators=(',', ':')).encode('ascii') + b'\n'


def new_marker() -> bytes:
    return encode_marker(str(uuid.uuid4()), datetime.datetime.now(datetime.timezone.utc).strftime('%Y-%m-%d'))


def valid_marker(data: bytes) -> bool:
    try:
        doc = json.loads(data.decode('ascii'))
    except (ValueError, UnicodeDecodeError):
        return False
    return (isinstance(doc, dict) and set(doc) == {'format', 'kind', 'media', 'prepared'} and doc['format'] == MARKER_FORMAT
            and doc['kind'] == MARKER_KIND and isinstance(doc['media'], str) and bool(_UUID4.fullmatch(doc['media']))
            and (doc['prepared'] is None or (isinstance(doc['prepared'], str) and bool(_DATE.fullmatch(doc['prepared'])))))


def _device(path):
    try:
        return os.stat(path).st_dev
    except OSError:
        return None


class Observations:
    """What the tool learns about the world, in one replaceable place so that tests can control it exactly (they never depend
    on where the host happens to put its temporary directory)."""

    def __init__(self, stat_dev=_device, paths=None, environ=None):
        self.stat_dev = stat_dev
        self.environ = os.environ if environ is None else environ
        self.paths = paths if paths is not None else (
            ('the system volume', os.path.abspath(os.sep)), ('your home folder volume', os.path.expanduser('~')),
            ('the current working volume', os.getcwd()), ('the Python installation volume', sys.executable or ''),
            ('the volume holding this tool', os.path.dirname(os.path.abspath(__file__))))

    def forbidden(self) -> dict:
        """device number -> why it can never be backup media."""
        out = {}
        for what, p in self.paths:
            d = self.stat_dev(p) if p else None
            if d is not None:
                out.setdefault(d, what)
        sysdrive = self.environ.get('SystemDrive')
        if sysdrive:
            d = self.stat_dev(sysdrive + os.sep)
            if d is not None:
                out.setdefault(d, 'the system drive')
        return out

    def is_volume_root(self, vol) -> bool:
        """The held directory is the root of its own mounted volume: its parent lies on another device."""
        try:
            return os.stat('..', dir_fd=vol.fd).st_dev != vol.dev
        except OSError:
            return False


class Volume:
    """One volume root opened once and held. Every read and write goes through the held descriptor, never through the path."""

    def __init__(self, root: str):
        if not supported():
            raise Refused('this computer cannot bind the operation to the volume safely; use --print-marker and the manual '
                          'procedure in docs/MEDIA-PREPARATION.md')
        if not root or not os.path.isabs(root):
            raise Refused('give the full path of the volume root (for example /media/you/CUE_BACKUP)')
        self.root = root
        try:
            if os.path.islink(root):
                raise Refused('that path is a link, not a volume')
            self.fd = os.open(root, os.O_RDONLY | _O_DIR | _O_NOFOLLOW)
        except OSError as e:
            raise Refused('that path is not a folder on a mounted volume') from e
        st = os.fstat(self.fd)
        self.dev, self.ino = st.st_dev, st.st_ino

    def close(self):
        try:
            os.close(self.fd)
        except OSError:
            pass

    def names(self):
        try:
            return os.listdir(self.fd)
        except OSError as e:
            raise Refused(f'the volume cannot be read: {e.strerror or e}') from e

    def exists(self, name) -> bool:
        try:
            os.stat(name, dir_fd=self.fd, follow_symlinks=False)
            return True
        except FileNotFoundError:
            return False

    def read(self, name, limit=2048) -> bytes:
        fd = os.open(name, os.O_RDONLY | _O_NOFOLLOW, dir_fd=self.fd)
        try:
            if not stat.S_ISREG(os.fstat(fd).st_mode):
                raise OSError('not a regular file')
            return os.read(fd, limit)
        finally:
            os.close(fd)

    def path_names_this_volume(self) -> bool:
        """The path still leads to the very directory that was confirmed. A different volume mounted there has a different
        device number or inode. (This is a check, not the protection: the writes themselves never use the path.)"""
        try:
            st = os.stat(self.root)
        except OSError:
            return False
        return (st.st_dev, st.st_ino) == (self.dev, self.ino)


def inspect(vol: Volume, obs: Observations, allow_other: bool = False) -> str:
    """'write' or 'already' for a volume this tool may mark; raises Refused (nothing written) otherwise. Reads only through
    the held volume."""
    if not obs.is_volume_root(vol):
        raise Refused('that folder is not the ROOT of a mounted volume; name the volume itself, not a folder inside it')
    bad = obs.forbidden().get(vol.dev)
    if bad:
        raise Refused(f'this volume is {bad}; it can never be backup media')
    names = vol.names()
    if any(n.lower().endswith(AUDIO_EXTENSIONS) for n in names):
        raise Refused('this volume holds audio files at its root: it looks like a Cue playback USB stick and is never '
                      'converted into backup media; use a separate, empty stick')
    if MARKER_NAME in names:
        try:
            data = vol.read(MARKER_NAME)
        except OSError:
            raise Refused('a different file already uses the marker name') from None
        if not valid_marker(data):
            raise Refused('a different file already uses the marker name; nothing was changed')
        return 'already'
    other = [n for n in names if n.lower() not in HOUSEKEEPING and not n.startswith('CUE_')]
    if other and not allow_other:
        raise Refused('this volume already holds other files (' + ', '.join(sorted(other)[:5]) + '); use an empty stick, or '
                      'pass --allow-other-files if you are certain it is meant for backups')
    return 'write'


def write_marker(vol: Volume) -> str:
    """Create the marker exclusively through the held volume, durably, and verify it. On failure remove only a file that is
    provably the one this call created (same inode as the descriptor it holds), never another file under that name."""
    data = new_marker()
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | _O_NOFOLLOW | getattr(os, 'O_BINARY', 0)
    try:
        fd = os.open(MARKER_NAME, flags, 0o644, dir_fd=vol.fd)
    except FileExistsError:
        raise Refused('the marker appeared while this ran; nothing was changed') from None
    except OSError as e:
        raise Refused(f'the marker could not be created: {e.strerror or e} (is the stick write-protected?)') from e
    mine = os.fstat(fd)
    ok = False
    try:
        with os.fdopen(fd, 'wb') as f:
            view, n = memoryview(data), 0
            while n < len(data):
                k = f.write(view[n:])
                if not k:
                    raise OSError('short write')
                n += k
            f.flush()
            os.fsync(f.fileno())
        if vol.read(MARKER_NAME) != data or not valid_marker(data):
            raise OSError('the marker read back differently')
        ok = True
        return json.loads(data.decode('ascii'))['media']
    except OSError as e:
        raise Refused(f'the marker could not be written completely: {e.strerror or e}') from e
    finally:
        if not ok:
            try:
                now = os.stat(MARKER_NAME, dir_fd=vol.fd, follow_symlinks=False)
                if (now.st_dev, now.st_ino) == (mine.st_dev, mine.st_ino):
                    os.unlink(MARKER_NAME, dir_fd=vol.fd)
            except OSError:
                pass


def main(argv=None, stdin=None, out=None, obs=None) -> int:
    out = out or sys.stdout
    obs = obs or Observations()
    ap = argparse.ArgumentParser(description='Mark a formatted removable volume as Cue backup media (writes one small file).')
    ap.add_argument('volume', nargs='?')
    ap.add_argument('--dry-run', action='store_true', help='check only; write nothing')
    ap.add_argument('--yes', action='store_true', help='do not ask for confirmation')
    ap.add_argument('--allow-other-files', action='store_true', help='allow non-audio files already on the volume')
    ap.add_argument('--print-marker', action='store_true',
                    help='print a new marker (manual procedure, for computers that cannot do this safely); touches no volume')
    a = ap.parse_args(argv)
    if a.print_marker:
        print(new_marker().decode('ascii'), end='', file=out)
        return 0
    if not a.volume:
        ap.error('the volume root is required')
    vol = None
    try:
        vol = Volume(os.path.abspath(a.volume))
        state = inspect(vol, obs, a.allow_other_files)
        if state == 'already':
            print(f'{vol.root} is already marked as Cue backup media. Nothing was changed.', file=out)
            return 0
        if a.dry_run:
            print(f'{vol.root} can be marked. Dry run: nothing was written.', file=out)
            return 0
        if not a.yes:
            print(f'This will write ONE file ({MARKER_NAME}) at the root of {vol.root}.\n'
                  'Nothing is formatted, erased or changed. Type yes to continue: ', end='', file=out)
            out.flush()
            if (stdin or sys.stdin).readline().strip().lower() != 'yes':
                print('Cancelled. Nothing was changed.', file=out)
                return 1
        # the confirmation belongs to THIS held volume: prove the path still names it, then look at it again, then write
        if not vol.path_names_this_volume():
            raise Refused('the volume at that path changed after you confirmed; start again with the stick you intend')
        if inspect(vol, obs, a.allow_other_files) != 'write':
            raise Refused('the volume changed after you confirmed')
        media = write_marker(vol)
    except Refused as e:
        print(f'Refused: {e}. Nothing was changed.', file=out)
        return 2
    finally:
        if vol is not None:
            vol.close()
    print(f'Marked {vol.root} as Cue backup media ({media}). Eject it safely before unplugging.', file=out)
    return 0


if __name__ == '__main__':
    sys.exit(main())
