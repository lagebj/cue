package local.cue.display;

import java.security.MessageDigest;
import java.security.SecureRandom;
import javax.crypto.SecretKeyFactory;
import javax.crypto.spec.PBEKeySpec;

/**
 * Local maintenance authorisation for a dedicated display: a PIN chosen on the device itself (there is no built-in or
 * universal one), kept only as a salted PBKDF2 hash, with a bounded lock-out after repeated mistakes and a time-limited
 * session that never survives a reboot. It guards against casual and accidental access to Android; it is not a defence
 * against someone with USB debugging enabled (ADB is the owner's recovery route, see docs/DISPLAY-PROVISIONING.md).
 */
final class Maintenance {
    static final int MIN_PIN = 6, MAX_PIN = 16;
    static final long SESSION_MS = 30L * 60 * 1000;
    static final int FREE_ATTEMPTS = 5;
    static final long BASE_LOCKOUT_MS = 30000, MAX_LOCKOUT_MS = 15L * 60 * 1000;
    static final int DEFAULT_ITERATIONS = 20000;

    enum Outcome { OK, WRONG, LOCKED, NOT_CONFIGURED }

    enum PinResult { OK, TOO_SHORT, NOT_DIGITS, NOT_AUTHORISED }

    private static final String HASH = "maint.hash", UNTIL = "maint.until", FAILS = "maint.fails", LOCK = "maint.lock", ESCAPE = "maint.escape";

    private final Store store;
    private final String bootId;
    private final int iterations;

    /** @param bootId identifies this boot (/proc/sys/kernel/random/boot_id): a session from another boot is void */
    Maintenance(Store store, String bootId, int iterations) {
        this.store = store;
        this.bootId = bootId == null ? "" : bootId;
        this.iterations = iterations;
    }

    boolean configured() {
        return store.get(HASH) != null;
    }

    boolean escapeTested() {
        return "1".equals(store.get(ESCAPE));
    }

    /** Sets or changes the PIN. A first PIN needs nothing; changing one needs an authorised session. */
    PinResult setPin(String pin, long now) {
        if (pin == null || pin.length() < MIN_PIN) {
            return PinResult.TOO_SHORT;
        }
        if (pin.length() > MAX_PIN || !pin.matches("[0-9]+")) {
            return PinResult.NOT_DIGITS;
        }
        if (configured() && !active(now)) {
            return PinResult.NOT_AUTHORISED;
        }
        byte[] salt = new byte[16];
        new SecureRandom().nextBytes(salt);
        store.put(HASH, iterations + ":" + hex(salt) + ":" + hex(derive(pin, salt, iterations)));
        store.remove(FAILS);
        store.remove(LOCK);
        return PinResult.OK;
    }

    Outcome authorize(String pin, long now) {
        if (!configured()) {
            return Outcome.NOT_CONFIGURED;
        }
        if (lockedUntil(now) > 0) {
            return Outcome.LOCKED;
        }
        if (pin != null && matches(pin)) {
            store.remove(FAILS);
            store.remove(LOCK);
            store.put(UNTIL, bootId + "|" + (now + SESSION_MS));
            store.put(ESCAPE, "1");
            return Outcome.OK;
        }
        int fails = number(store.get(FAILS)) + 1;
        store.put(FAILS, Integer.toString(fails));
        if (fails >= FREE_ATTEMPTS) {
            int shifts = Math.min(fails - FREE_ATTEMPTS, 20);
            long delay = Math.min(MAX_LOCKOUT_MS, BASE_LOCKOUT_MS << shifts);
            store.put(LOCK, Long.toString(now + delay));
        }
        return Outcome.WRONG;
    }

    /** The time (in the caller's clock) the lock-out ends, or 0 when none is in force at {@code now}. */
    long lockedUntil(long now) {
        long until = numberLong(store.get(LOCK));
        return until > now && until - now <= MAX_LOCKOUT_MS ? until : 0;
    }

    boolean active(long now) {
        String v = store.get(UNTIL);
        if (v == null) {
            return false;
        }
        int bar = v.indexOf('|');
        if (bar < 0 || !v.substring(0, bar).equals(bootId)) {
            return false;
        }
        long until = numberLong(v.substring(bar + 1));
        return until > now && until - now <= SESSION_MS;
    }

    /** Milliseconds left in the authorised session, 0 when there is none. */
    long remainingMs(long now) {
        if (!active(now)) {
            return 0;
        }
        String v = store.get(UNTIL);
        return numberLong(v.substring(v.indexOf('|') + 1)) - now;
    }

    void end() {
        store.remove(UNTIL);
    }

    private boolean matches(String pin) {
        String rec = store.get(HASH);
        String[] p = rec == null ? new String[0] : rec.split(":");
        if (p.length != 3) {
            return false;
        }
        try {
            int it = Integer.parseInt(p[0]);
            if (it < 1 || it > 1000000) {
                return false;
            }
            return MessageDigest.isEqual(unhex(p[2]), derive(pin, unhex(p[1]), it));
        } catch (RuntimeException e) {
            return false;
        }
    }

    private static byte[] derive(String pin, byte[] salt, int iterations) {
        try {
            return SecretKeyFactory.getInstance("PBKDF2WithHmacSHA1").generateSecret(new PBEKeySpec(pin.toCharArray(), salt, iterations, 160)).getEncoded();
        } catch (Exception e) {
            throw new IllegalStateException("PBKDF2 unavailable", e);
        }
    }

    private static int number(String s) {
        return (int) Math.min(Integer.MAX_VALUE, numberLong(s));
    }

    private static long numberLong(String s) {
        try {
            return s == null ? 0 : Long.parseLong(s.trim());
        } catch (NumberFormatException e) {
            return 0;
        }
    }

    private static String hex(byte[] b) {
        StringBuilder sb = new StringBuilder();
        for (byte x : b) {
            sb.append(String.format("%02x", x & 0xff));
        }
        return sb.toString();
    }

    private static byte[] unhex(String s) {
        if (s.length() % 2 != 0) {
            throw new IllegalArgumentException("odd length");
        }
        byte[] b = new byte[s.length() / 2];
        for (int i = 0; i < b.length; i++) {
            b[i] = (byte) Integer.parseInt(s.substring(2 * i, 2 * i + 2), 16);
        }
        return b;
    }
}
