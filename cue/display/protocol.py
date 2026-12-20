"""The display link framing (version 1): bounded, self-checking frames over a byte stream (stdlib only).

    offset  size  field
    0       2     magic "CD"
    2       1     link version (1)
    3       1     type: 1 STATUS (payload = the unmodified, already validated status.json bytes)
                        2 NOTICE (payload = small JSON {"link": ..., "detail": ...}: why no status is being sent)
    4       4     payload length, big endian, 1..32768
    8       n     payload
    8+n     4     CRC-32 (zlib) over bytes 2 .. 8+n-1, big endian

STATUS carries the publisher's own bytes, so the application instance, `seq` and `mono` are never restamped. The
stream has no other state: a reconnect starts a new parser. A reader that finds garbage drops one byte and scans
for the next magic, so a damaged frame costs at most that frame. The Android parser (android/) implements the same
algorithm; tests/fixtures/display/frames.json holds the vectors both are tested against.
"""
import json
import struct
import zlib

from ..presentation import MAX_BYTES

MAGIC = b'CD'
VERSION = 1
T_STATUS, T_NOTICE = 1, 2
KNOWN_TYPES = (T_STATUS, T_NOTICE)
HEADER = struct.Struct('>2sBBI')
HEADER_SIZE = HEADER.size           # 8
TRAILER_SIZE = 4
MAX_PAYLOAD = MAX_BYTES             # the status contract's own cap: one message, never more
MAX_FRAME = HEADER_SIZE + MAX_PAYLOAD + TRAILER_SIZE
NOTICE_LINKS = ('waiting', 'stale', 'invalid', 'incompatible')
MAX_NOTICE_DETAIL = 200


def encode(ftype: int, payload: bytes) -> bytes:
    if ftype not in KNOWN_TYPES:
        raise ValueError(f'unknown frame type {ftype}')
    if not 1 <= len(payload) <= MAX_PAYLOAD:
        raise ValueError(f'payload must be 1..{MAX_PAYLOAD} bytes, not {len(payload)}')
    head = HEADER.pack(MAGIC, VERSION, ftype, len(payload))
    return head + payload + struct.pack('>I', zlib.crc32(head[2:] + payload))


def notice(link: str, detail: str) -> bytes:
    """A NOTICE frame. `detail` is a short fixed summary, never file paths or exception text."""
    if link not in NOTICE_LINKS:
        raise ValueError(f'unknown notice link {link!r}')
    body = {'link': link, 'detail': detail[:MAX_NOTICE_DETAIL]}
    return encode(T_NOTICE, json.dumps(body, ensure_ascii=True, separators=(',', ':')).encode('ascii'))


class FrameParser:
    """Incremental parser: feed() arbitrary chunks, get events back.

    ('frame', type, payload)   a complete, CRC-verified frame of a known type
    ('unsupported', type)      complete and CRC-verified but of a type this version does not know: skipped
    ('error', code)            code is 'sync' (bytes before a magic were dropped), 'version' (magic with another
                               link version), 'length' (impossible length) or 'crc' (damaged frame)
    The buffer never holds more than one maximal frame plus the chunk being processed."""

    def __init__(self):
        self._buf = bytearray()

    def reset(self) -> None:
        self._buf.clear()

    def feed(self, data: bytes) -> list[tuple]:
        buf, out = self._buf, []
        buf += data
        while True:
            i = buf.find(MAGIC)
            if i < 0:
                keep = 1 if buf.endswith(MAGIC[:1]) else 0
                if len(buf) > keep:
                    out.append(('error', 'sync'))
                del buf[:len(buf) - keep]
                return out
            if i > 0:
                out.append(('error', 'sync'))
                del buf[:i]
            if len(buf) < HEADER_SIZE:
                return out
            _, version, ftype, length = HEADER.unpack_from(buf)
            if version != VERSION:
                out.append(('error', 'version'))
                del buf[:1]
                continue
            if not 1 <= length <= MAX_PAYLOAD:
                out.append(('error', 'length'))
                del buf[:1]
                continue
            total = HEADER_SIZE + length + TRAILER_SIZE
            if len(buf) < total:
                return out
            if struct.unpack_from('>I', buf, total - TRAILER_SIZE)[0] != zlib.crc32(bytes(buf[2:total - TRAILER_SIZE])):
                out.append(('error', 'crc'))
                del buf[:1]
                continue
            payload = bytes(buf[HEADER_SIZE:HEADER_SIZE + length])
            del buf[:total]
            out.append(('frame', ftype, payload) if ftype in KNOWN_TYPES else ('unsupported', ftype))
