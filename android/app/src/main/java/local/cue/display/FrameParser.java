package local.cue.display;

import java.util.ArrayList;
import java.util.List;
import java.util.zip.CRC32;

/**
 * The display link framing (docs/DISPLAY.md, cue/display/protocol.py): "CD", link version, type, 4-byte length,
 * payload, CRC-32. Feed it whatever the USB read returned; it keeps at most one maximal frame buffered, resyncs on
 * the next magic after any damage, and reports what happened. Same algorithm as the Python reference parser and
 * tested against the same vectors (tests/fixtures/display/frames.json). Pure Java.
 */
final class FrameParser {
    static final int VERSION = 1, T_STATUS = 1, T_NOTICE = 2;
    static final int MAX_PAYLOAD = 32768, HEADER = 8, TRAILER = 4;

    /** kind: "frame", "unsupported" or "error"; code is the error name for errors. */
    static final class Event {
        final String kind;
        final int type;
        final byte[] payload;
        final String code;

        Event(String kind, int type, byte[] payload, String code) {
            this.kind = kind;
            this.type = type;
            this.payload = payload;
            this.code = code;
        }
    }

    private final byte[] buf = new byte[HEADER + MAX_PAYLOAD + TRAILER + 16384 + 16];
    private int len;

    void reset() {
        len = 0;
    }

    List<Event> feed(byte[] data, int off, int n) {
        List<Event> out = new ArrayList<Event>();
        int pos = off, end = off + n;
        while (pos < end) {
            // keep the buffer bounded: take only what fits, process, then take more
            int take = Math.min(end - pos, buf.length - len);
            System.arraycopy(data, pos, buf, len, take);
            len += take;
            pos += take;
            drain(out);
        }
        return out;
    }

    private int find() {
        for (int i = 0; i + 1 < len; i++) {
            if (buf[i] == 'C' && buf[i + 1] == 'D') {
                return i;
            }
        }
        return -1;
    }

    private void drop(int n) {
        System.arraycopy(buf, n, buf, 0, len - n);
        len -= n;
    }

    private void drain(List<Event> out) {
        while (true) {
            int i = find();
            if (i < 0) {
                int keep = len > 0 && buf[len - 1] == 'C' ? 1 : 0;
                if (len > keep) {
                    out.add(new Event("error", 0, null, "sync"));
                }
                drop(len - keep);
                return;
            }
            if (i > 0) {
                out.add(new Event("error", 0, null, "sync"));
                drop(i);
            }
            if (len < HEADER) {
                return;
            }
            int version = buf[2] & 0xff, type = buf[3] & 0xff;
            long length = ((buf[4] & 0xffL) << 24) | ((buf[5] & 0xffL) << 16) | ((buf[6] & 0xffL) << 8) | (buf[7] & 0xffL);
            if (version != VERSION) {
                out.add(new Event("error", 0, null, "version"));
                drop(1);
                continue;
            }
            if (length < 1 || length > MAX_PAYLOAD) {
                out.add(new Event("error", 0, null, "length"));
                drop(1);
                continue;
            }
            int total = HEADER + (int) length + TRAILER;
            if (len < total) {
                return;
            }
            CRC32 crc = new CRC32();
            crc.update(buf, 2, total - TRAILER - 2);
            long want = ((buf[total - 4] & 0xffL) << 24) | ((buf[total - 3] & 0xffL) << 16) | ((buf[total - 2] & 0xffL) << 8) | (buf[total - 1] & 0xffL);
            if (crc.getValue() != want) {
                out.add(new Event("error", 0, null, "crc"));
                drop(1);
                continue;
            }
            byte[] payload = new byte[(int) length];
            System.arraycopy(buf, HEADER, payload, 0, (int) length);
            drop(total);
            if (type == T_STATUS || type == T_NOTICE) {
                out.add(new Event("frame", type, payload, null));
            } else {
                out.add(new Event("unsupported", type, null, null));
            }
        }
    }
}
