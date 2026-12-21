package local.cue.display;

import java.util.ArrayList;
import java.util.List;

/**
 * Bounds what the app itself does after a stuck accessory reader (ReaderWatchdog): how often it ends its own process
 * and how often it schedules its own relaunch. A fresh process has no reader, so one stuck reader cannot normally repeat
 * on its own; this only makes sure that no unforeseen fault becomes an endless kill-and-restart cycle.
 *
 * What it can and cannot guarantee: it counts only the kills and relaunch alarms of this app. Android may start the app
 * again by itself (the persistent HOME activity, the USB accessory attach event); those starts are not controlled here, but
 * each one begins a process with no reader, and a process that is held (see {@link Plan#held}) stays up and shows why.
 * If the bookkeeping cannot be saved the guard fails open: the PR 14 recovery never depends on it.
 *
 * Times are SystemClock.elapsedRealtime values; entries from the future (another boot) are discarded.
 */
final class RestartGuard {
    static final int MAX_IN_WINDOW = 3, MAX_KILLS = 3;
    static final long WINDOW_MS = 60000;
    /** While held, how often the activity looks again. */
    static final long HOLD_RETRY_MS = 5000;
    private static final String RELAUNCHES = "restart.times", KILLS = "kill.times";

    private RestartGuard() {
    }

    static final class Plan {
        /** End this process now (frees the accessory). */
        final boolean kill;
        /** Also schedule this app's own relaunch. */
        final boolean relaunch;
        /** Too many recoveries lately: do nothing for now, keep running and show a degraded note; ask again later. */
        final boolean held;

        Plan(boolean kill, boolean relaunch, boolean held) {
            this.kill = kill;
            this.relaunch = relaunch;
            this.held = held;
        }
    }

    static Plan plan(Store store, long now, boolean started, boolean maintenance) {
        List<Long> kills = recent(store, KILLS, now);
        if (kills.size() >= MAX_KILLS) {
            return new Plan(false, false, true);
        }
        kills.add(now);
        save(store, KILLS, kills);                     // a failed save only loses bookkeeping, never the recovery
        boolean relaunch = started && !maintenance && allow(store, now);
        return new Plan(true, relaunch, false);
    }

    /** True and recorded when another relaunch is acceptable now; false when the recent history says it would be a loop. */
    static boolean allow(Store store, long now) {
        List<Long> recent = recent(store, RELAUNCHES, now);
        boolean ok = recent.size() < MAX_IN_WINDOW;
        if (ok) {
            recent.add(now);
        }
        save(store, RELAUNCHES, recent);
        return ok;
    }

    private static List<Long> recent(Store store, String key, long now) {
        List<Long> recent = new ArrayList<Long>();
        String raw = store.get(key);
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
        return recent;
    }

    private static void save(Store store, String key, List<Long> times) {
        StringBuilder sb = new StringBuilder();
        for (Long t : times) {
            sb.append(sb.length() == 0 ? "" : ",").append(t);
        }
        Kv.put(store, key, sb.toString());
    }
}
