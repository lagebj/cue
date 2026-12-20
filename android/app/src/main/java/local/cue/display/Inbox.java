package local.cue.display;

import java.util.List;

/**
 * Bytes in, at most one event out. One instance per accessory connection (a reconnect starts a new parser). It
 * parses frames, ignores damaged or unsupported input without ever raising, and returns only the NEWEST event of a
 * read: the latest state is the only state that matters, and nothing queues up behind a busy screen. The Android
 * layer supplies bytes and a clock; this class is pure Java and runs in the JVM tests.
 */
final class Inbox {
    /** What the screen should apply to its StatusLink. */
    static final class Event {
        final byte[] status;          // a STATUS payload (the publisher's message bytes), or null
        final Notice notice;          // or a host notice
        final boolean disconnected;   // or: the accessory is gone
        final long at;                // receipt time on this device's monotonic clock

        Event(byte[] status, Notice notice, boolean disconnected, long at) {
            this.status = status;
            this.notice = notice;
            this.disconnected = disconnected;
            this.at = at;
        }

        StatusLink.View applyTo(StatusLink link) {
            if (disconnected) {
                return link.disconnected(at);
            }
            if (status != null) {
                return link.update(status, at);
            }
            return link.notice(notice.link, notice.detail, at);
        }
    }

    final FrameParser parser = new FrameParser();
    int framingErrors, unsupportedFrames, ignoredNotices;

    Event onBytes(byte[] data, int n, long at) {
        List<FrameParser.Event> events = parser.feed(data, 0, n);
        Event newest = null;
        for (FrameParser.Event e : events) {
            if ("frame".equals(e.kind)) {
                if (e.type == FrameParser.T_STATUS) {
                    newest = new Event(e.payload, null, false, at);
                } else {
                    Notice notice = Notice.parse(e.payload);
                    if (notice == null) {
                        ignoredNotices++;
                    } else {
                        newest = new Event(null, notice, false, at);
                    }
                }
            } else if ("unsupported".equals(e.kind)) {
                unsupportedFrames++;
            } else {
                framingErrors++;
                if ("version".equals(e.code)) {
                    newest = new Event(null, Notice.of(StatusLink.INCOMPATIBLE, "display link protocol version is not supported"), false, at);
                }
            }
        }
        return newest;
    }

    static Event disconnected(long at) {
        return new Event(null, null, true, at);
    }
}
