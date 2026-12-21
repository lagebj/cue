package local.cue.display;

import android.app.Activity;
import android.content.Intent;
import android.os.Bundle;

/**
 * The HOME entry of dedicated operation. It has no screen: it starts the real display in its own task and ends. It was added
 * on the hypothesis that Android 5.0 refuses startLockTask for a home-stack task; the ZenPad did not confirm that (the
 * refusals came from an invisible USB permission activity in front), so this indirection is kept because it is harmless and
 * was part of the build that passed the reboot test, not because it is known to be necessary.
 */
public class Home extends Activity {
    @Override
    protected void onCreate(Bundle state) {
        super.onCreate(state);
        startActivity(new Intent(this, MainActivity.class).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK | Intent.FLAG_ACTIVITY_CLEAR_TOP | Intent.FLAG_ACTIVITY_SINGLE_TOP));
        finish();
    }
}
