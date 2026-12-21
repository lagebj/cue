package local.cue.display;

import java.security.MessageDigest;
import java.security.SecureRandom;
import java.util.Arrays;
import java.util.Collections;
import javax.crypto.SecretKeyFactory;
import javax.crypto.spec.PBEKeySpec;

/**
 * Local maintenance authorisation for a dedicated display: a PIN chosen on the device itself (there is no built-in or
 * universal one), kept only as a salted PBKDF2 hash, with a bounded lock-out after repeated mistakes and a time-limited
 * session that never survives a reboot. It guards against casual and accidental access to Android; it is not a defence
 * against someone with USB debugging enabled (ADB is the owner's recovery route, see docs/DISPLAY-PROVISIONING.md).
 *
 * Nothing is authorised unless its state reached storage: a PIN, a session or a failure counter that could not be saved is
 * reported as STORAGE_ERROR and grants nothing.
 */
final class Maintenance {
    static final int MIN_PIN = 6, MAX_PIN = 16;
    static final long SESSION_MS = 30L * 60 * 1000;
    static final int FREE_ATTEMPTS = 5;
    static final long BASE_LOCKOUT_MS = 30000, MAX_LOCKOUT_MS = 15L * 60 * 1000;
    static final int DEFAULT_ITERATIONS = 20000;

    enum Outcome { OK, WRONG, LOCKED, NOT_CONFIGURED, STORAGE_ERROR }

    enum PinResult { OK, TOO_SHORT, NOT_DIGITS, NOT_AUTHORISED, STORAGE_ERROR }

    private static final String HASH = "maint.hash", UNTIL = "maint.until", FAILS = "maint.fails", LOCK = "maint.lock", ESCAPE = "maint.escape",
            RESET = "maint.reset";

    private final Store store;
    private final String bootId;
    private final int iterations;
    private boolean endedHere;      // this instance ended the session, even if the removal could not be saved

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

    /** True when the credential was cleared by the ADB-assisted recovery and no new PIN has been chosen yet. */
    boolean wasResetByRecovery() {
        return "1".equals(store.get(RESET)) && !configured();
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
        String record = iterations + ":" + hex(salt) + ":" + hex(derive(pin, salt, iterations));
        return store.write(Kv.map(HASH, record), Arrays.asList(FAILS, LOCK, RESET)) ? PinResult.OK : PinResult.STORAGE_ERROR;
    }

    Outcome authorize(String pin, long now) {
        if (!configured()) {
            return Outcome.NOT_CONFIGURED;
        }
        if (lockedUntil(now) > 0) {
            return Outcome.LOCKED;
        }
        if (pin != null && matches(pin)) {
            boolean hadEscape = escapeTested();
            // one write; the session marker is the last entry so a torn write cannot leave a live session without the rest
            boolean saved = store.write(Kv.map(ESCAPE, "1", UNTIL, bootId + "|" + (now + SESSION_MS)), Arrays.asList(FAILS, LOCK));
            if (!saved) {
                store.write(Collections.<String, String>emptyMap(), hadEscape ? Collections.singletonList(UNTIL) : Arrays.asList(UNTIL, ESCAPE));
                return Outcome.STORAGE_ERROR;
            }
            endedHere = false;
            return Outcome.OK;
        }
        int fails = number(store.get(FAILS)) + 1;
        java.util.Map<String, String> put = Kv.map(FAILS, Integer.toString(fails));
        if (fails >= FREE_ATTEMPTS) {
            int shifts = Math.min(fails - FREE_ATTEMPTS, 20);
            put.put(LOCK, Long.toString(now + Math.min(MAX_LOCKOUT_MS, BASE_LOCKOUT_MS << shifts)));
        }
        // a mistake that cannot be counted must not become a free retry
        return store.write(put, Collections.<String>emptyList()) ? Outcome.WRONG : Outcome.STORAGE_ERROR;
    }

    /** The time (in the caller's clock) the lock-out ends, or 0 when none is in force at {@code now}. */
    long lockedUntil(long now) {
        long until = numberLong(store.get(LOCK));
        return until > now && until - now <= MAX_LOCKOUT_MS ? until : 0;
    }

    boolean active(long now) {
        if (endedHere) {
            return false;
        }
        long until = sessionUntil();
        return until > now && until - now <= SESSION_MS;
    }

    /** When the live session ends (the caller's clock), 0 when there is none. */
    long expiresAt(long now) {
        return active(now) ? sessionUntil() : 0;
    }

    /** Milliseconds left in the authorised session, 0 when there is none. */
    long remainingMs(long now) {
        return active(now) ? sessionUntil() - now : 0;
    }

    /** Ends the session. False when the end could not be saved: this instance still stops acting, the stored session runs out by itself. */
    boolean end() {
        endedHere = true;
        return store.write(Collections.<String, String>emptyMap(), Collections.singletonList(UNTIL));
    }

    /**
     * ADB-assisted recovery of a forgotten PIN (RecoveryReceiver): clears ONLY the credential, its session and its lock-out.
     * The dedicated flag, the hiding journal, the tested-escape mark and every policy stay as they are.
     */
    boolean resetCredential() {
        return store.write(Kv.map(RESET, "1"), Arrays.asList(HASH, UNTIL, FAILS, LOCK));
    }

    private long sessionUntil() {
        String v = store.get(UNTIL);
        if (v == null) {
            return 0;
        }
        int bar = v.indexOf('|');
        if (bar < 0 || !v.substring(0, bar).equals(bootId)) {
            return 0;
        }
        return numberLong(v.substring(bar + 1));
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
