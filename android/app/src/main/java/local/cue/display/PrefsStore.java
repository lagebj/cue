package local.cue.display;

import android.content.Context;
import android.content.SharedPreferences;

import java.util.Collection;
import java.util.HashMap;
import java.util.Map;

/**
 * The persisted dedicated-device state: private to this app, synchronous (a kill right after a change must not lose it) and
 * honest about failure. One {@code commit()} carries every related key, so they reach storage together or not at all; if the
 * commit fails the in-memory copy (which SharedPreferences updates anyway) is put back, so a later read never reports state
 * that was not saved.
 */
final class PrefsStore implements Store {
    private final SharedPreferences prefs;

    PrefsStore(Context context) {
        prefs = context.getSharedPreferences("cue.dedicated", Context.MODE_PRIVATE);
    }

    public String get(String key) {
        return prefs.getString(key, null);
    }

    public boolean write(Map<String, String> puts, Collection<String> removes) {
        Map<String, String> before = new HashMap<String, String>();
        for (String k : puts.keySet()) {
            before.put(k, prefs.getString(k, null));
        }
        for (String k : removes) {
            before.put(k, prefs.getString(k, null));
        }
        SharedPreferences.Editor e = prefs.edit();
        for (Map.Entry<String, String> p : puts.entrySet()) {
            e.putString(p.getKey(), p.getValue());
        }
        for (String k : removes) {
            e.remove(k);
        }
        if (e.commit()) {
            return true;
        }
        SharedPreferences.Editor undo = prefs.edit();       // best effort: keep memory equal to disk
        for (Map.Entry<String, String> b : before.entrySet()) {
            if (b.getValue() == null) {
                undo.remove(b.getKey());
            } else {
                undo.putString(b.getKey(), b.getValue());
            }
        }
        undo.commit();
        return false;
    }
}
