package local.cue.display;

import android.content.BroadcastReceiver;
import android.content.Context;
import android.content.Intent;
import android.util.Log;

/**
 * ADB-assisted recovery of a forgotten maintenance PIN. It is protected by android.permission.DUMP, which only the ADB shell
 * (and the system) holds, so no installed application can send it; anyone who can send it can also run `pm clear` on this
 * app, so it adds no power, it only avoids the collateral damage of clearing all data. It clears the PIN, its session and its
 * lock-out and nothing else: the dedicated flag, the hiding journal, device ownership and every policy stay. It accepts no
 * parameter, sets no PIN and grants no session; the next PIN is chosen on the tablet. It is not reachable without USB
 * debugging and is not a network interface.
 */
public class RecoveryReceiver extends BroadcastReceiver {
    static final String ACTION = "local.cue.display.RESET_MAINTENANCE_PIN";

    @Override
    public void onReceive(Context context, Intent intent) {
        if (intent == null || !ACTION.equals(intent.getAction())) {
            return;
        }
        Maintenance m = new Maintenance(new PrefsStore(context), DedicatedController.bootId(), Maintenance.DEFAULT_ITERATIONS);
        boolean done = m.resetCredential();
        Log.w("CueDisplay", "maintenance PIN reset over ADB: " + (done ? "done" : "NOT saved"));
        setResultCode(done ? 1 : 0);
        setResultData(done ? "maintenance PIN cleared; choose a new one on the tablet now" : "could not save; nothing changed");
    }
}
