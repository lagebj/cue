package local.cue.display;

/**
 * The concealed part of maintenance entry: TAPS quick taps inside WINDOW_MS. It only opens the PIN screen; it is never
 * authorisation by itself.
 */
final class TapSequence {
    static final int TAPS = 7;
    static final long WINDOW_MS = 4000;

    private final long[] times = new long[TAPS];
    private int count;

    /** Records a tap at {@code now}; true when this tap completes the sequence (and the sequence then starts over). */
    boolean tap(long now) {
        if (count == TAPS) {
            System.arraycopy(times, 1, times, 0, TAPS - 1);
            count = TAPS - 1;
        }
        times[count++] = now;
        if (count == TAPS && now - times[0] <= WINDOW_MS) {
            count = 0;
            return true;
        }
        return false;
    }
}
