package local.cue.display;

import android.app.Activity;
import android.content.Intent;
import android.os.Bundle;

/**
 * The HOME entry of dedicated operation. It has no screen: it starts the real display in its own task and ends. Android 5.0
 * refuses startLockTask for a task that lives in the home stack ("Invalid task, not in foreground", ZenPad, 2026-12-20),
 * so the display itself must never be the home-stack activity.
 */
public class Home extends Activity {
    @Override
    protected void onCreate(Bundle state) {
        super.onCreate(state);
        startActivity(new Intent(this, MainActivity.class).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK | Intent.FLAG_ACTIVITY_CLEAR_TOP | Intent.FLAG_ACTIVITY_SINGLE_TOP));
        finish();
    }
}
