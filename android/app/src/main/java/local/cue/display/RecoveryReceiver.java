package local.cue.display;

import android.content.BroadcastReceiver;
import android.content.ComponentName;
import android.content.Context;
import android.content.Intent;
import android.content.pm.PackageManager;
import android.util.Log;

/**
 * ADB-assisted recovery of a forgotten maintenance PIN, narrowed in two ways.
 *
 * Exposure: the component is DISABLED in the manifest, so normal operation has no such receiver at all. An operator with ADB
 * enables it for the recovery (`pm enable`), sends the broadcast, and the receiver disables itself after it cleared the PIN;
 * it is also disabled when a maintenance session is entered with the PIN and whenever the APK is replaced (Android restores
 * the manifest default). If recovery is interrupted it stays enabled until one of those happens or `pm disable` is run.
 *
 * Trust while enabled: it requires android.permission.DUMP. That is a signature|system|development permission on Android
 * 5.0, so it is held by the ADB shell but also by any platform-signed or system package that was granted it; the boundary
 * is every holder of the permission, not the shell alone. Anything that can hold it could also act on this app in other ways through ADB-level or system-level
 * access (for example `pm clear`), so the receiver adds no new power, but the boundary is "DUMP holders", and which installed
 * packages hold it on the tablet is an inspection result (android/tools/permission-holders.sh), not an assumption.
 *
 * What it does: no parameter, no PIN, no session. It clears only the PIN, its session and its lock-out. The dedicated flag,
 * the hiding journal, device ownership and every policy stay. It never talks to Cue Core and is not a network interface.
 */
public class RecoveryReceiver extends BroadcastReceiver {
    static final String ACTION = "local.cue.display.RESET_MAINTENANCE_PIN";

    /** Closes the recovery window: harmless when already closed. */
    static void close(Context context) {
        try {
            context.getPackageManager().setComponentEnabledSetting(new ComponentName(context, RecoveryReceiver.class),
                    PackageManager.COMPONENT_ENABLED_STATE_DISABLED, PackageManager.DONT_KILL_APP);
        } catch (RuntimeException e) {
            Log.w("CueDisplay", "recovery receiver could not be disabled: " + e);
        }
    }

    @Override
    public void onReceive(Context context, Intent intent) {
        if (intent == null || !ACTION.equals(intent.getAction())) {
            return;
        }
        Maintenance m = new Maintenance(new PrefsStore(context), DedicatedController.bootId(), Maintenance.DEFAULT_ITERATIONS);
        boolean done = m.resetCredential();
        Log.w("CueDisplay", "maintenance PIN reset over ADB: " + (done ? "done" : "NOT saved"));
        if (done) {
            close(context);                      // one use per enablement; a failed attempt stays enabled so it can be repeated
        }
        setResultCode(done ? 1 : 0);
        setResultData(done ? "maintenance PIN cleared and the recovery receiver disabled; choose a new PIN on the tablet now"
                : "could not save; nothing changed, the receiver stays enabled for a retry");
    }
}
