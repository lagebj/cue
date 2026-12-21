package local.cue.display;

import java.util.Collections;
import java.util.LinkedHashMap;
import java.util.Map;

/** Single-key conveniences over {@link Store#write}; each returns whether the change was persisted. */
final class Kv {
    private Kv() {
    }

    static boolean put(Store s, String key, String value) {
        return s.write(Collections.singletonMap(key, value), Collections.<String>emptyList());
    }

    static boolean remove(Store s, String key) {
        return s.write(Collections.<String, String>emptyMap(), Collections.singletonList(key));
    }

    static boolean write(Store s, Map<String, String> puts, java.util.Collection<String> removes) {
        return s.write(puts, removes);
    }

    /** An insertion-ordered map builder: order matters for the marker that makes a state live (written last). */
    static Map<String, String> map(String... kv) {
        Map<String, String> m = new LinkedHashMap<String, String>();
        for (int i = 0; i + 1 < kv.length; i += 2) {
            m.put(kv[i], kv[i + 1]);
        }
        return m;
    }
}
