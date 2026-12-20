package local.cue.display;

import java.math.BigDecimal;
import java.math.BigInteger;
import java.util.Arrays;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;

/**
 * Decoding and validation of the cue.status contract (schema_version 1): a line-for-line counterpart of
 * cue.presentation.decode() and its _SPEC. Anything that is not exactly the documented contract is INVALID or
 * INCOMPATIBLE, never a state to show. tests/fixtures/display/parity.json pins the two implementations together.
 */
final class Contract {
    static final String SCHEMA = "cue.status";
    static final int[] SUPPORTED = {1};
    static final int MAX_BYTES = 32768;
    static final int MAX_TEXT = 1024, MAX_ITEMS = 64, MAX_COUNT = 1000000;

    /** The outcome of decode(): either a payload or a link verdict (INVALID or INCOMPATIBLE) with its reason. */
    static final class Decoded {
        final Map<String, Object> payload;
        final String link;
        final String reason;

        Decoded(Map<String, Object> payload, String link, String reason) {
            this.payload = payload;
            this.link = link;
            this.reason = reason;
        }
    }

    interface Rule {
        boolean ok(Object v);
    }

    /** A nested object specification; nullable means JSON null is acceptable instead of the object. */
    static final class Spec {
        final Map<String, Object> fields = new LinkedHashMap<String, Object>();
        boolean nullable;
    }

    private static final class Optional implements Rule {
        final Rule inner;

        Optional(Rule inner) {
            this.inner = inner;
        }

        public boolean ok(Object v) {
            return inner.ok(v);
        }
    }

    static final String[] LIFECYCLES = {"initialising", "operational", "shutting_down"};
    static final String[] ENGINE_STATES = {"empty", "ready", "starting", "playing", "stopping", "complete", "error"};
    static final String[] IMPORT_STATES = {"idle", "detected", "waiting", "scanning", "fingerprinting", "reserving", "copying",
            "verifying", "validating", "pending", "activated", "unchanged", "empty", "failed", "cancelled", "ambiguous", "removed"};
    static final String[] OUTCOME_RESULTS = {"activated", "unchanged", "failed", "cancelled", "ambiguous", "empty"};
    static final String[] AUDIO_STATES = {"ready", "unavailable", "ambiguous", "null", "unknown"};
    static final String[] CONTROLLER_STATES = {"none", "disabled", "searching", "disconnected", "connected", "ready",
            "permission_denied", "ambiguous", "grab_failed", "sync_lost", "error"};
    static final String[] ORIGINS = {"cache", "development_source", "none"};

    private static final BigInteger TWO53 = BigInteger.valueOf(2).pow(53), TWO62 = BigInteger.valueOf(2).pow(62);

    // -- rules --------------------------------------------------------------------------------------
    static Rule bool(final boolean none) {
        return new Rule() {
            public boolean ok(Object v) {
                return v instanceof Boolean || (none && v == null);
            }
        };
    }

    static Rule integer(final BigInteger lo, final BigInteger hi, final boolean none) {
        return new Rule() {
            public boolean ok(Object v) {
                if (v == null) {
                    return none;
                }
                return v instanceof BigInteger && ((BigInteger) v).compareTo(lo) >= 0 && ((BigInteger) v).compareTo(hi) <= 0;
            }
        };
    }

    static Rule integer(long lo, long hi, boolean none) {
        return integer(BigInteger.valueOf(lo), BigInteger.valueOf(hi), none);
    }

    /** Integers and finite reals within bounds; booleans are not numbers. Compared exactly, never by lossy conversion. */
    static Rule number(final double lo, final double hi, final boolean none) {
        final BigDecimal blo = new BigDecimal(lo), bhi = new BigDecimal(hi);
        return new Rule() {
            public boolean ok(Object v) {
                if (v == null) {
                    return none;
                }
                BigDecimal d;
                if (v instanceof BigInteger) {
                    d = new BigDecimal((BigInteger) v);
                } else if (v instanceof Double) {
                    double x = (Double) v;
                    if (Double.isNaN(x) || Double.isInfinite(x)) {
                        return false;
                    }
                    d = new BigDecimal(x);
                } else {
                    return false;
                }
                return d.compareTo(blo) >= 0 && d.compareTo(bhi) <= 0;
            }
        };
    }

    static Rule text(final boolean none, final boolean empty, final int limit) {
        return new Rule() {
            public boolean ok(Object v) {
                if (v == null) {
                    return none;
                }
                if (!(v instanceof String)) {
                    return false;
                }
                String t = (String) v;
                return t.codePointCount(0, t.length()) <= limit && (empty || !t.isEmpty());
            }
        };
    }

    static Rule text(boolean none) {
        return text(none, true, MAX_TEXT);
    }

    static Rule oneOf(final String[] values) {
        return new Rule() {
            public boolean ok(Object v) {
                return v instanceof String && Arrays.asList(values).contains(v);
            }
        };
    }

    static Rule list(final Rule item) {
        return new Rule() {
            public boolean ok(Object v) {
                if (!(v instanceof List) || ((List<?>) v).size() > MAX_ITEMS) {
                    return false;
                }
                for (Object o : (List<?>) v) {
                    if (!item.ok(o)) {
                        return false;
                    }
                }
                return true;
            }
        };
    }

    private static Spec obj(Object... kv) {
        Spec s = new Spec();
        for (int k = 0; k < kv.length; k += 2) {
            s.fields.put((String) kv[k], kv[k + 1]);
        }
        return s;
    }

    private static final Spec SPEC = build();

    private static Spec build() {
        Spec outcome = obj("result", oneOf(OUTCOME_RESULTS), "ok", bool(false), "detail", text(true),
                "previous_setlist_retained", bool(false));
        outcome.nullable = true;
        return obj(
                "app", obj("version", text(false), "instance", text(false, false, 64), "lifecycle", oneOf(LIFECYCLES)),
                "seq", integer(BigInteger.ZERO, TWO53, false), "mono", number(0, 1e10, false),
                "heartbeat_interval", number(0.01, 60, false),
                "playback", obj(
                        "state", oneOf(ENGINE_STATES), "armed", bool(false), "position", integer(1, MAX_COUNT, true),
                        "total", integer(0, MAX_COUNT, false),
                        "filename", text(true), "previous_filename", text(true), "next_filename", text(true),
                        "duration", number(0, 1e7, true), "elapsed", number(0, 1e7, true), "remaining", number(0, 1e7, true),
                        "progress", number(0, 1, true), "progress_is_estimate", bool(false),
                        "session", integer(BigInteger.ZERO, TWO53, true), "error", text(true),
                        "go", obj("available", bool(false), "reason", text(true))),
                "setlist", obj("id", text(true), "cues", integer(0, MAX_COUNT, false), "valid", bool(false), "origin", oneOf(ORIGINS),
                        "previous_available", bool(false), "confirmed_this_session", bool(false), "warnings", list(text(false))),
                "import", obj(
                        "state", oneOf(IMPORT_STATES), "phase", text(true), "in_progress", bool(false), "progress", number(0, 1, true),
                        "current", text(true), "detail", text(true), "pending", bool(false),
                        "last_outcome", outcome,
                        "errors", list(text(false)), "warnings", list(text(false))),
                "audio", obj("state", oneOf(AUDIO_STATES), "selection", text(true), "missing", bool(false), "ambiguous", bool(false),
                        "indeterminate", new Optional(bool(false)), "null_output", bool(false), "interface", text(true),
                        "interfaces", list(text(false)), "detail", text(true)),
                "controller", obj("configured", bool(false), "state", oneOf(CONTROLLER_STATES), "available", bool(false),
                        "device", text(true), "detail", text(true), "last_command", text(true), "last_accepted", bool(true)),
                "storage", obj("known", bool(false), "cache_usage_bytes", integer(BigInteger.ZERO, TWO62, true),
                        "cache_capacity_bytes", integer(BigInteger.ZERO, TWO62, true),
                        "free_bytes", integer(BigInteger.ZERO, TWO62, true), "warnings", list(text(false))));
    }

    @SuppressWarnings("unchecked")
    private static String check(Object obj, Spec spec, String path) {
        if (spec.nullable && obj == null) {
            return null;
        }
        if (!(obj instanceof Map)) {
            return path + " must be an object";
        }
        Map<String, Object> m = (Map<String, Object>) obj;
        for (Map.Entry<String, Object> e : spec.fields.entrySet()) {
            String key = e.getKey();
            Object rule = e.getValue();
            if (!m.containsKey(key)) {
                if (rule instanceof Optional) {
                    continue;
                }
                return path + "." + key + " missing";
            }
            if (rule instanceof Spec) {
                String problem = check(m.get(key), (Spec) rule, path + "." + key);
                if (problem != null) {
                    return problem;
                }
            } else if (!((Rule) rule).ok(m.get(key))) {
                return path + "." + key + " invalid";
            }
        }
        return null;
    }

    @SuppressWarnings("unchecked")
    private static String structure(Map<String, Object> p) {
        String problem = check(p, SPEC, "status");
        if (problem != null) {
            return problem;
        }
        Map<String, Object> pb = (Map<String, Object>) p.get("playback");
        Object position = pb.get("position");
        if (position != null && ((BigInteger) position).compareTo((BigInteger) pb.get("total")) > 0) {
            return "playback.position beyond total";
        }
        return null;
    }

    /** Never throws: every malformed input is a verdict. */
    @SuppressWarnings("unchecked")
    static Decoded decode(byte[] raw) {
        if (raw.length > MAX_BYTES) {
            return new Decoded(null, StatusLink.INVALID, "payload larger than " + MAX_BYTES + " bytes");
        }
        Object p;
        try {
            p = Json.parse(raw);
        } catch (Json.JsonException e) {
            return new Decoded(null, StatusLink.INVALID, "not valid JSON: " + e.kind);
        } catch (RuntimeException e) {
            return new Decoded(null, StatusLink.INVALID, "not valid JSON: " + e.getClass().getSimpleName());
        } catch (StackOverflowError e) {
            return new Decoded(null, StatusLink.INVALID, "not valid JSON: RecursionError");
        }
        if (!(p instanceof Map) || !SCHEMA.equals(((Map<String, Object>) p).get("schema"))) {
            return new Decoded(null, StatusLink.INVALID, "not a cue.status message");
        }
        Map<String, Object> m = (Map<String, Object>) p;
        Object v = m.get("schema_version");
        if (!(v instanceof BigInteger)) {
            return new Decoded(null, StatusLink.INVALID, "schema_version missing");
        }
        boolean supported = false;
        for (int s : SUPPORTED) {
            supported |= BigInteger.valueOf(s).equals(v);
        }
        if (!supported) {
            return new Decoded(null, StatusLink.INCOMPATIBLE, "schema version " + v + " is not supported (supported: [1])");
        }
        String problem;
        try {
            problem = structure(m);
        } catch (RuntimeException e) {
            problem = "validation failed unexpectedly (" + e.getClass().getSimpleName() + ")";
        }
        return problem != null ? new Decoded(null, StatusLink.INVALID, problem) : new Decoded(m, null, null);
    }
}
