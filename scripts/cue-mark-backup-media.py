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


class Refused(Exception):
    pass


def encode_marker(media_uuid: str, prepared: str) -> bytes:
    return json.dumps({'format': MARKER_FORMAT, 'kind': MARKER_KIND, 'media': media_uuid, 'prepared': prepared},
                      sort_keys=True, separators=(',', ':')).encode('ascii') + b'\n'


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


def forbidden_devices() -> dict:
    """The volumes that can never be backup media: the system volume, the user's home, the working directory and the one
    holding this interpreter."""
    out = {}
    for what, p in (('the system volume', os.path.abspath(os.sep)), ('your home folder volume', os.path.expanduser('~')),
                    ('the current working volume', os.getcwd()), ('the Python installation volume', sys.executable or ''),
                    ('the volume holding this tool', os.path.dirname(os.path.abspath(__file__)))):
        d = _device(p) if p else None
        if d is not None:
            out.setdefault(d, what)
    sysdrive = os.environ.get('SystemDrive')
    if sysdrive:
        d = _device(sysdrive + os.sep)
        if d is not None:
            out.setdefault(d, 'the system drive')
    return out


def inspect(root: str, allow_other: bool = False, forbidden=None) -> str:
    """Return 'write' or 'already' for a volume this tool may mark; raise Refused (nothing written) otherwise."""
    if not root or not os.path.isabs(root):
        raise Refused('give the full path of the volume root (for example /media/you/CUE_BACKUP or E:\\)')
    if os.path.islink(root) or not os.path.isdir(root):
        raise Refused('that path is not a folder on a mounted volume')
    if not os.path.ismount(root):
        raise Refused('that folder is not the ROOT of a mounted volume; name the volume itself, not a folder inside it')
    bad = (forbidden if forbidden is not None else forbidden_devices()).get(_device(root))
    if bad:
        raise Refused(f'this volume is {bad}; it can never be backup media')
    marker = os.path.join(root, MARKER_NAME)
    try:
        names = os.listdir(root)
    except OSError as e:
        raise Refused(f'the volume cannot be read: {e.strerror or e}') from e
    if any(n.lower().endswith(AUDIO_EXTENSIONS) for n in names):
        raise Refused('this volume holds audio files at its root: it looks like a Cue playback USB stick and is never '
                      'converted into backup media; use a separate, empty stick')
    if os.path.lexists(marker):
        try:
            with open(marker, 'rb') as f:
                data = f.read(2048)
        except OSError as e:
            raise Refused(f'the existing marker cannot be read: {e.strerror or e}') from e
        if os.path.islink(marker) or not valid_marker(data):
            raise Refused('a different file already uses the marker name; nothing was changed')
        return 'already'
    other = [n for n in names if n.lower() not in HOUSEKEEPING and not n.startswith('CUE_')]
    if other and not allow_other:
        raise Refused('this volume already holds other files (' + ', '.join(sorted(other)[:5]) + '); use an empty stick, or '
                      'pass --allow-other-files if you are certain it is meant for backups')
    return 'write'


def write_marker(root: str) -> str:
    """Create the marker exclusively, durably, and verify it; remove only the file this call created if anything fails."""
    media = str(uuid.uuid4())
    data = encode_marker(media, datetime.datetime.now(datetime.timezone.utc).strftime('%Y-%m-%d'))
    path = os.path.join(root, MARKER_NAME)
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, 'O_NOFOLLOW', 0) | getattr(os, 'O_BINARY', 0)
    try:
        fd = os.open(path, flags, 0o644)
    except FileExistsError:
        raise Refused('the marker appeared while this ran; nothing was changed') from None
    except OSError as e:
        raise Refused(f'the marker could not be created: {e.strerror or e} (is the stick write-protected?)') from e
    created = True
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
        with open(path, 'rb') as f:
            if f.read(2048) != data or not valid_marker(data):
                raise OSError('the marker read back differently')
        created = False
        return media
    except OSError as e:
        raise Refused(f'the marker could not be written completely: {e.strerror or e}') from e
    finally:
        if created:
            try:
                os.unlink(path)
            except OSError:
                pass


def main(argv=None, stdin=None, out=None) -> int:
    out = out or sys.stdout
    ap = argparse.ArgumentParser(description='Mark a formatted removable volume as Cue backup media (writes one small file).')
    ap.add_argument('volume')
    ap.add_argument('--dry-run', action='store_true', help='check only; write nothing')
    ap.add_argument('--yes', action='store_true', help='do not ask for confirmation')
    ap.add_argument('--allow-other-files', action='store_true', help='allow non-audio files already on the volume')
    a = ap.parse_args(argv)
    root = os.path.abspath(a.volume) if a.volume else a.volume
    try:
        state = inspect(root, a.allow_other_files)
        if state == 'already':
            print(f'{root} is already marked as Cue backup media. Nothing was changed.', file=out)
            return 0
        if a.dry_run:
            print(f'{root} can be marked. Dry run: nothing was written.', file=out)
            return 0
        if not a.yes:
            print(f'This will write ONE file ({MARKER_NAME}) at the root of {root}.\n'
                  'Nothing is formatted, erased or changed. Type yes to continue: ', end='', file=out)
            out.flush()
            if (stdin or sys.stdin).readline().strip().lower() != 'yes':
                print('Cancelled. Nothing was changed.', file=out)
                return 1
        media = write_marker(root)
    except Refused as e:
        print(f'Refused: {e}. Nothing was changed.', file=out)
        return 2
    print(f'Marked {root} as Cue backup media ({media}). Eject it safely before unplugging.', file=out)
    return 0


if __name__ == '__main__':
    sys.exit(main())
