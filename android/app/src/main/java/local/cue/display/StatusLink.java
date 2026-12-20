package local.cue.display;

import java.math.BigDecimal;
import java.math.BigInteger;
import java.math.RoundingMode;
import java.util.Map;

/**
 * Receiver-side freshness for ONE status source, a counterpart of cue.presentation.StatusLink(same_host=False).
 *
 * Time is the caller's monotonic clock in milliseconds (SystemClock.elapsedRealtime on the device); the publisher's
 * own timestamp is never used, because the two devices share no clock. The accepted message only moves forward
 * (a higher sequence, or a new application instance); duplicates, replays and reordered messages change neither the
 * accepted state nor the freshness time, and after a malformed message only a strictly newer sequence (or a new
 * instance) restores the picture.
 *
 * Android additions the Python reference has no use for: notice() applies the host adapter's verdict (why it sends
 * no status), and disconnected() marks the USB link as gone at once, so a state received earlier is never shown as
 * current after the cable or accessory is lost.
 *
 * Not thread safe: use it from one thread (the UI thread).
 */
final class StatusLink {
    static final String WAITING = "waiting", LIVE = "live", STALE = "stale", INCOMPATIBLE = "incompatible",
            INVALID = "invalid", SHUTDOWN = "shutdown";
    static final long STALE_AFTER_MS = 2000;

    static final class View {
        final String link;
        final Map<String, Object> payload;   // for STALE only the last KNOWN state
        final Readiness.Assessment assessment;
        final String note;
        final Long ageMs;

        View(String link, Map<String, Object> payload, String note, Long ageMs) {
            this.link = link;
            this.payload = payload;
            this.note = note;
            this.ageMs = ageMs;
            this.assessment = Readiness.assess(link, payload, note);
        }
    }

    private String instance;
    private long seq = -1;
    private String lifecycle;
    private long advanced;
    private Map<String, Object> payload;
    private String invalidLink, invalidReason;
    private long invalidAt;
    private String forcedStale;

    /** raw is the message bytes, or null when there is none. */
    View update(byte[] raw, long now) {
        if (raw == null) {
            if (instance == null) {
                return new View(WAITING, null, "no status from Cue yet", null);
            }
            return judge(now, "status file disappeared");
        }
        Contract.Decoded d = Contract.decode(raw);
        if (d.payload == null) {
            setInvalid(d.link, d.reason, now);
            return new View(d.link, null, d.reason, null);
        }
        String note = null;
        Map<String, Object> app = Readiness.map(d.payload.get("app"));
        String inst = (String) app.get("instance");
        long s = ((BigInteger) d.payload.get("seq")).longValue();
        if (!inst.equals(instance) || s > seq) {
            if (instance != null && !inst.equals(instance)) {
                note = "new application instance";
            }
            instance = inst;
            seq = s;
            lifecycle = (String) app.get("lifecycle");
            advanced = now;
            payload = d.payload;
            invalidLink = invalidReason = forcedStale = null;
        } else if (invalidLink != null) {
            return new View(invalidLink, null, invalidReason, null);
        }
        return judge(now, note);
    }

    /** Re-judge with the passage of time only (the UI timer). Never refreshes anything. */
    View evaluate(long now) {
        if (invalidLink != null) {
            if (now - invalidAt <= STALE_AFTER_MS) {
                return new View(invalidLink, null, invalidReason, null);
            }
            return new View(STALE, null, "no fresh heartbeat for " + seconds(now - invalidAt) + " s", now - invalidAt);
        }
        if (instance == null) {
            return new View(WAITING, null, "no status from Cue yet", null);
        }
        return judge(now, null);
    }

    /** The host adapter says why it is sending no status. link is waiting, stale, invalid or incompatible. */
    View notice(String link, String detail, long now) {
        if (INVALID.equals(link) || INCOMPATIBLE.equals(link)) {
            setInvalid(link, detail, now);
            return new View(link, null, detail, null);
        }
        if (instance == null) {
            return new View(WAITING, null, "no status from Cue yet", null);
        }
        forcedStale = detail;
        return judge(now, null);
    }

    /** The USB accessory went away: nothing received before is current any more. */
    View disconnected(long now) {
        invalidLink = invalidReason = null;
        forcedStale = "USB link to Cue lost";
        if (instance == null) {
            return new View(WAITING, null, "no status from Cue yet", null);
        }
        return judge(now, null);
    }

    private void setInvalid(String link, String reason, long now) {
        invalidLink = link;
        invalidReason = reason;
        invalidAt = now;
    }

    private View judge(long now, String note) {
        long age = now - advanced;
        if (invalidLink != null) {           // only reachable with no message: nothing valid is on show
            return new View(STALE, null, note, age);
        }
        if ("shutting_down".equals(lifecycle)) {
            return new View(SHUTDOWN, payload, note != null ? note : "Cue is shutting down", age);
        }
        boolean stale = age > STALE_AFTER_MS || forcedStale != null;
        if (stale) {
            String why = note != null ? note : forcedStale != null ? forcedStale : "no fresh heartbeat for " + seconds(Math.max(age, 0)) + " s";
            return new View(STALE, payload, why, age);
        }
        return new View(LIVE, payload, note, age);
    }

    /** Python's f"{x:.1f}" (round half to even on the exact value) for milliseconds. */
    static String seconds(long ms) {
        return new BigDecimal(ms / 1000.0).setScale(1, RoundingMode.HALF_EVEN).toPlainString();
    }
}
