package local.cue.display;

/**
 * Detects an accessory reader that cannot be stopped (hardware defect D1, docs/ACCEPTANCE.md M8).
 *
 * The reader thread blocks in a read() on the accessory descriptor. Closing that descriptor does not wake a read that
 * is already blocked, and on the ZenPad (Android 5.0.2) the kernel's acc_read sometimes stays blocked after the cable
 * was pulled. The kernel then keeps /dev/usb_accessory open, Android cannot open it for the next accessory, and the
 * tablet never re-enters accessory mode until the process ends. Nothing in a process can interrupt that read, so the
 * only recovery is to let the process end and start it again.
 *
 * This class holds no Android types and no timers: the activity tells it when a reader was told to stop and asks, with
 * the current time, whether the reader is overdue. It decides nothing else.
 */
final class ReaderWatchdog {
    /** How long a reader told to stop may take to end by itself. A healthy reader ends within milliseconds. */
    static final long GRACE_MS = 2000;

    /** The one question asked of a reader (a Thread in the app). */
    interface Alive {
        boolean isAlive();
    }

    private Alive reader;
    private long closedAt;

    /** The reader was told to stop at {@code now}. A repeated call for the same reader keeps the first time. */
    void closing(Alive r, long now) {
        if (r == null || !r.isAlive()) {
            clear();
            return;
        }
        if (r != reader) {
            reader = r;
            closedAt = now;
        }
    }

    /** True when a reader that was told to stop is still alive after the grace period: the process must restart. */
    boolean overdue(long now) {
        if (reader == null) {
            return false;
        }
        if (!reader.isAlive()) {
            clear();
            return false;
        }
        return now - closedAt >= GRACE_MS;
    }

    void clear() {
        reader = null;
    }
}
