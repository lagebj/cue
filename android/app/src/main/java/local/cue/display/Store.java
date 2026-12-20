package local.cue.display;

import java.util.Collection;
import java.util.Map;

/**
 * The persisted state of dedicated-device operation (SharedPreferences on the tablet, a map in tests). This state is part
 * of the recovery contract (credential, session, dedicated flag, hiding journal), so a write either reaches storage or the
 * caller is told it did not. Related keys are written in ONE all-or-nothing call.
 */
interface Store {
    String get(String key);

    /** Applies {@code puts} and {@code removes} together. False when the change was not persisted (nothing may be assumed saved). */
    boolean write(Map<String, String> puts, Collection<String> removes);
}
