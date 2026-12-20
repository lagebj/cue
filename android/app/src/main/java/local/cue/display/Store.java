package local.cue.display;

/** The few persisted strings the dedicated-device logic needs (SharedPreferences on the tablet, a map in tests). */
interface Store {
    String get(String key);

    void put(String key, String value);

    void remove(String key);
}
