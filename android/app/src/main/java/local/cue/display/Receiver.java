package local.cue.display;

import java.util.List;

/**
 * The whole receive pipeline behind the accessory descriptor, as ONE state machine with ONE owner:
 *
 *   USB read -> FrameParser -> status decoder / notice -> StatusLink (sequence + freshness) -> latest View -> UI
 *
 * Every parsed message is applied to the StatusLink IN ARRIVAL ORDER, whatever the USB read boundaries were: sequence 12
 * followed by 11 in one read leaves 12 accepted; an invalid notice between them is honoured; a new application instance
 * mid-read is adopted. Only the resulting presentation (the latest View) is coalesced for the screen, so a slow UI
 * can never make transport messages queue up, and nothing is dropped before the contract has judged it.
 *
 * Threading: all methods are synchronized on this object. The reader thread of a connection calls onBytes() and
 * readerEnded(); the UI thread calls evaluate(), view() and end(). A connection is identified by the generation that
 * connect() returned: once end() or a newer connect() has happened, calls carrying an older generation do nothing,
 * so an obsolete reader can never replace the state of the current connection. Work done under the lock is bounded:
 * at most one 16 KiB read worth of frames, each at most 32 KiB.
 */
final class Receiver {
    private final StatusLink link = new StatusLink();
    private FrameParser parser;
    private int generation;
    private boolean open;
    private StatusLink.View view;
    int framingErrors, unsupportedFrames, ignoredNotices, appliedMessages;

    Receiver(long now) {
        view = link.evaluate(now);
    }

    /** A new accessory connection: fresh parser, previous connection (if any) obsolete. Returns its generation. */
    synchronized int connect() {
        parser = new FrameParser();
        open = true;
        return ++generation;
    }

    /** True when something was applied (the screen should be refreshed). Obsolete generations are ignored. */
    synchronized boolean onBytes(int gen, byte[] data, int n, long at) {
        if (gen != generation || !open) {
            return false;
        }
        boolean applied = false;
        List<FrameParser.Event> events = parser.feed(data, 0, n);
        for (FrameParser.Event e : events) {
            if ("frame".equals(e.kind)) {
                if (e.type == FrameParser.T_STATUS) {
                    view = link.update(e.payload, at);
                    appliedMessages++;
                    applied = true;
                } else {
                    Notice notice = Notice.parse(e.payload);
                    if (notice == null) {
                        ignoredNotices++;
                    } else {
                        view = link.notice(notice.link, notice.detail, at);
                        appliedMessages++;
                        applied = true;
                    }
                }
            } else if ("unsupported".equals(e.kind)) {
                unsupportedFrames++;
            } else {
                framingErrors++;
                if ("version".equals(e.code)) {
                    view = link.notice(StatusLink.INCOMPATIBLE, "display link protocol version is not supported", at);
                    appliedMessages++;
                    applied = true;
                }
            }
        }
        return applied;
    }

    /** The reader of this connection stopped (EOF or error). True if it was the current one (the caller then closes). */
    synchronized boolean readerEnded(int gen, long at) {
        if (gen != generation || !open) {
            return false;
        }
        open = false;
        view = link.disconnected(at);
        return true;
    }

    /** The UI ends the current connection (detach, stop, replacement). Idempotent. */
    synchronized void end(long at) {
        generation++;                    // every reader of the old connection is obsolete from now on
        if (open) {
            open = false;
            view = link.disconnected(at);
        }
    }

    /** The time-only re-judgement of the UI timer; never refreshes anything. */
    synchronized StatusLink.View evaluate(long at) {
        view = link.evaluate(at);
        return view;
    }

    synchronized StatusLink.View view() {
        return view;
    }

    synchronized boolean isOpen() {
        return open;
    }

    synchronized int generation() {
        return generation;
    }

    /** Tests only: the link behind the pipeline (for the "file vanished" step that has no wire representation). */
    synchronized StatusLink linkForTest() {
        return link;
    }
}
