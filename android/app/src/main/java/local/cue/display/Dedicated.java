package local.cue.display;

/**
 * The decisions of dedicated-device mode, free of Android types. Dedicated mode is a persisted, deliberate choice; it only
 * ever locks the screen to this app when Android would actually permit it, and an authorised maintenance session always
 * wins. When anything required is missing the app stays an ordinary read-only display (never half locked).
 */
final class Dedicated {
    private Dedicated() {
    }

    enum Mode { UNMANAGED, MANAGED, DEDICATED, MAINTENANCE, DEGRADED }

    enum Action { NONE, ENTER_LOCK_TASK, LEAVE_LOCK_TASK }

    static final class State {
        final boolean deviceOwner, enabled, lockTaskPermitted, inLockTask, maintenance;

        State(boolean deviceOwner, boolean enabled, boolean lockTaskPermitted, boolean inLockTask, boolean maintenance) {
            this.deviceOwner = deviceOwner;
            this.enabled = enabled;
            this.lockTaskPermitted = lockTaskPermitted;
            this.inLockTask = inLockTask;
            this.maintenance = maintenance;
        }
    }

    static Mode mode(State s) {
        if (s.maintenance) {
            return Mode.MAINTENANCE;
        }
        if (!s.enabled) {
            return s.deviceOwner ? Mode.MANAGED : Mode.UNMANAGED;
        }
        return s.deviceOwner && s.lockTaskPermitted ? Mode.DEDICATED : Mode.DEGRADED;
    }

    /**
     * The lock-task allowlist. Besides this app it holds com.android.systemui, because on Android 5.0 the USB permission and
     * "use by default" dialog is a SystemUI activity and a locked task may not start activities of other packages
     * ("Attempted Lock Task Mode violation", observed on the ZenPad on 2026-12-20): without it a replugged accessory could
     * never be authorised while the display is locked. It admits no other package.
     */
    static String[] lockTaskPackages(String own) {
        return new String[] {own, "com.android.systemui"};
    }

    static final long PERMISSION_DELAY_MS = 20000;

    /**
     * Whether the app may itself ask Android for accessory permission. At boot in dedicated mode the permission normally
     * arrives with the attach event (the stored "use by default" choice); asking first created a SystemUI permission
     * activity that was never visible on the ZenPad yet sat in front, so Android refused lock-task ("Invalid task, not in
     * foreground"). An ordinary display asks immediately, as before.
     */
    static boolean mayRequestPermission(boolean dedicatedEnabled, long sinceProcessStartMs) {
        return !dedicatedEnabled || sinceProcessStartMs >= PERMISSION_DELAY_MS;
    }

    /** What to do with the lock-task session whenever the screen becomes visible. */
    static Action onVisible(State s) {
        if (mode(s) == Mode.DEDICATED) {
            return s.inLockTask ? Action.NONE : Action.ENTER_LOCK_TASK;
        }
        return s.inLockTask ? Action.LEAVE_LOCK_TASK : Action.NONE;
    }

    /**
     * Whether a process ended because its accessory reader was stuck (ReaderWatchdog) may schedule its own relaunch: only
     * while the screen was ours, never over an authorised maintenance session, and never in a restart loop.
     */
    static boolean shouldRelaunch(boolean started, boolean maintenance, boolean guardAllows) {
        return started && !maintenance && guardAllows;
    }
}
