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
