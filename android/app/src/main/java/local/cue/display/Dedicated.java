package local.cue.display;

import java.util.ArrayList;
import java.util.List;

/**
 * The decisions of dedicated-device mode, free of Android types. Dedicated mode is a persisted, deliberate choice; it only
 * ever locks the screen to this app when Android would actually permit it, and an authorised maintenance session always
 * wins. The state separates what was asked for (the persisted flag) from what can be observed (owner, permission, the
 * actual lock, the HOME component, the last reconcile), so the app never calls itself operational merely because a flag
 * is set.
 */
final class Dedicated {
    private Dedicated() {
    }

    /**
     * UNMANAGED / MANAGED: dedicated mode is off (without / with device ownership). REQUESTED: switched on and nothing
     * observable is wrong, but the screen is not locked yet. OPERATIONAL: switched on, healthy and actually locked.
     * MAINTENANCE: an authorised session is open. DEGRADED: switched on but at least one observable fact is wrong.
     */
    enum Mode { UNMANAGED, MANAGED, REQUESTED, OPERATIONAL, MAINTENANCE, DEGRADED }

    enum Action { NONE, ENTER_LOCK_TASK, LEAVE_LOCK_TASK }

    static final class State {
        final boolean deviceOwner, enabled, lockTaskPermitted, inLockTask, maintenance, homeEnabled, reconcileOk;

        State(boolean deviceOwner, boolean enabled, boolean lockTaskPermitted, boolean inLockTask, boolean maintenance,
                boolean homeEnabled, boolean reconcileOk) {
            this.deviceOwner = deviceOwner;
            this.enabled = enabled;
            this.lockTaskPermitted = lockTaskPermitted;
            this.inLockTask = inLockTask;
            this.maintenance = maintenance;
            this.homeEnabled = homeEnabled;
            this.reconcileOk = reconcileOk;
        }
    }

    /** What is wrong right now, for a state in which dedicated mode was requested. Empty when nothing observable is wrong. */
    static List<String> problems(State s) {
        List<String> p = new ArrayList<String>();
        if (!s.deviceOwner) {
            p.add("not device owner");
        }
        if (!s.lockTaskPermitted) {
            p.add("lock-task not permitted for this package");
        }
        if (!s.homeEnabled) {
            p.add("HOME component disabled");
        }
        if (!s.reconcileOk) {
            p.add("last policy reconcile failed");
        }
        return p;
    }

    static Mode mode(State s) {
        if (s.maintenance) {
            return Mode.MAINTENANCE;
        }
        if (!s.enabled) {
            return s.deviceOwner ? Mode.MANAGED : Mode.UNMANAGED;
        }
        if (!problems(s).isEmpty()) {
            return Mode.DEGRADED;
        }
        return s.inLockTask ? Mode.OPERATIONAL : Mode.REQUESTED;
    }

    /** Operator text for the maintenance screen only; the playback display stays uncluttered. */
    static String describe(State s) {
        StringBuilder sb = new StringBuilder("Dedicated mode: ").append(mode(s));
        sb.append(s.enabled ? " (requested)" : " (off)");
        if (s.enabled) {
            for (String p : problems(s)) {
                sb.append("\n  problem: ").append(p);
            }
            sb.append("\nThe persistent HOME registration cannot be verified on Android 5.0; only the HOME component state is observed.");
        }
        return sb.toString();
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

    /** The observable state, from Android and the persisted outcome of the last reconcile. Shared by the app and its tests. */
    static State observe(PolicyPort port, Store store, boolean maintenanceActive, boolean inLockTask) {
        boolean owner = port.isDeviceOwner();
        String last = Provisioning.lastReconcile(store);
        return new State(owner, Provisioning.enabled(store), owner && port.isLockTaskPermitted(), inLockTask, maintenanceActive,
                port.isPersistentHome(), last == null || "ok".equals(last));
    }

    /**
     * What to do with the lock-task session whenever the screen becomes visible. A lock is only started when everything
     * observable is healthy; a lock that already exists is only released when dedicated mode is off, a maintenance session
     * is open or the ownership or permission behind it is gone (a failed reconcile alone never releases a working kiosk).
     */
    static Action onVisible(State s) {
        if (s.maintenance || !s.enabled || !s.deviceOwner || !s.lockTaskPermitted) {
            return s.inLockTask ? Action.LEAVE_LOCK_TASK : Action.NONE;
        }
        if (!s.reconcileOk || !s.homeEnabled) {
            return Action.NONE;
        }
        return s.inLockTask ? Action.NONE : Action.ENTER_LOCK_TASK;
    }

    /**
     * Whether a process ended because its accessory reader was stuck (ReaderWatchdog) may schedule its own relaunch: only
     * while the screen was ours, never over an authorised maintenance session, and never in a restart loop.
     */
    static boolean shouldRelaunch(boolean started, boolean maintenance, boolean guardAllows) {
        return started && !maintenance && guardAllows;
    }
}
