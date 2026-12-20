package local.cue.display;

import android.content.Context;
import android.content.SharedPreferences;

/** The persisted dedicated-device state: private to this app, synchronous (a kill right after a change must not lose it). */
final class PrefsStore implements Store {
    private final SharedPreferences prefs;

    PrefsStore(Context context) {
        prefs = context.getSharedPreferences("cue.dedicated", Context.MODE_PRIVATE);
    }

    public String get(String key) {
        return prefs.getString(key, null);
    }

    public void put(String key, String value) {
        prefs.edit().putString(key, value).commit();
    }

    public void remove(String key) {
        prefs.edit().remove(key).commit();
    }
}
