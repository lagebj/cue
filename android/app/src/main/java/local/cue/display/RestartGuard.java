package local.cue.display;

import java.util.ArrayList;
import java.util.List;

/**
 * Bounds the self-relaunches after a stuck accessory reader (ReaderWatchdog). A fresh process has no reader, so one stuck
 * reader cannot normally repeat on its own; this guard only makes sure that no unforeseen fault becomes an endless restart
 * loop. Times are SystemClock.elapsedRealtime values: entries from the future (another boot) are discarded.
 */
final class RestartGuard {
    static final int MAX_IN_WINDOW = 3;
    static final long WINDOW_MS = 60000;
    private static final String KEY = "restart.times";

    private RestartGuard() {
    }

    /** True and recorded when another relaunch is acceptable now; false when the recent history says it would be a loop. */
    static boolean allow(Store store, long now) {
        List<Long> recent = new ArrayList<Long>();
        String raw = store.get(KEY);
        if (raw != null) {
            for (String part : raw.split(",")) {
                try {
                    long t = Long.parseLong(part.trim());
                    if (t <= now && now - t < WINDOW_MS) {
                        recent.add(t);
                    }
                } catch (NumberFormatException ignored) {
                    // garbled history is ignored, never trusted to block recovery
                }
            }
        }
        boolean ok = recent.size() < MAX_IN_WINDOW;
        if (ok) {
            recent.add(now);
        }
        StringBuilder sb = new StringBuilder();
        for (Long t : recent) {
            sb.append(sb.length() == 0 ? "" : ",").append(t);
        }
        store.put(KEY, sb.toString());
        return ok;
    }
}
