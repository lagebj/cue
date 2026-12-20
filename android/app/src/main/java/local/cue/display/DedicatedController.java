package local.cue.display;

import android.app.Activity;
import android.app.ActivityManager;
import android.content.Context;
import android.os.SystemClock;
import android.util.Log;

import java.io.BufferedReader;
import java.io.FileReader;
import java.io.IOException;

/** Joins the tested decisions (Dedicated, Maintenance, Provisioning) to one activity: the only place that acts on them. */
final class DedicatedController {
    private static final String TAG = "CueDisplay";

    final Store store;
    final Maintenance maintenance;
    final AndroidPolicy policy;
    private final Activity activity;

    DedicatedController(Activity activity) {
        this.activity = activity;
        store = new PrefsStore(activity);
        maintenance = new Maintenance(store, bootId(), Maintenance.DEFAULT_ITERATIONS);
        policy = new AndroidPolicy(activity, activity);
    }

    static long now() {
        return SystemClock.elapsedRealtime();
    }

    /** Identifies this boot; a maintenance session from another boot is void. */
    static String bootId() {
        try {
            BufferedReader r = new BufferedReader(new FileReader("/proc/sys/kernel/random/boot_id"));
            try {
                String id = r.readLine();
                if (id != null && !id.trim().isEmpty()) {
                    return id.trim();
                }
            } finally {
                r.close();
            }
        } catch (IOException ignored) {
            // fall through to the wall-clock derived identity
        }
        return "t" + (System.currentTimeMillis() - SystemClock.elapsedRealtime()) / 5000;
    }

    boolean maintenanceActive() {
        return maintenance.active(now());
    }

    boolean inLockTask() {
        ActivityManager am = (ActivityManager) activity.getSystemService(Context.ACTIVITY_SERVICE);
        return am.isInLockTaskMode();
    }

    Dedicated.State state() {
        boolean owner = policy.isDeviceOwner();
        return new Dedicated.State(owner, Provisioning.enabled(store), owner && policy.isLockTaskPermitted(), inLockTask(), maintenanceActive());
    }

    /** Once per process: repair what an interrupted provisioning left behind. Never throws. */
    void reconcile() {
        try {
            Provisioning.Result r = Provisioning.reconcile(policy, store);
            Log.i(TAG, "dedicated reconcile: " + (r.ok ? "ok " : "FAILED ") + r.reason);
        } catch (RuntimeException e) {
            Log.w(TAG, "dedicated reconcile failed: " + e);
        }
    }

    /** Called whenever the screen is ours: enter or leave lock-task mode as the decision says. */
    Dedicated.Mode applyLock() {
        Dedicated.State s;
        try {
            s = state();
            Dedicated.Action a = Dedicated.onVisible(s);
            if (a == Dedicated.Action.ENTER_LOCK_TASK) {
                activity.startLockTask();
            } else if (a == Dedicated.Action.LEAVE_LOCK_TASK) {
                activity.stopLockTask();
            }
        } catch (RuntimeException e) {
            Log.w(TAG, "lock-task change failed; staying an ordinary display: " + e);
            return Dedicated.Mode.DEGRADED;
        }
        return Dedicated.mode(s);
    }
}
