package local.cue.display;

import java.io.ByteArrayOutputStream;
import java.io.File;
import java.io.FileInputStream;
import java.io.IOException;
import java.math.BigInteger;
import java.nio.charset.StandardCharsets;
import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.zip.CRC32;

/**
 * Plain-JVM tests of the display logic (no Android classes, no test framework to download). Run with
 * android/build.sh test, which passes the repository root: the parity and frame vectors are the Python
 * reference's own decisions (tests/fixtures/display/*.json) and the status fixtures are the real contract output.
 * Nothing here is physical evidence: it proves the receiver logic, not the USB path.
 */
public final class TestMain {
    private static int run, failed;
    private static File root;

    interface Body {
        void run() throws Exception;
    }

    static void test(String name, Body body) {
        run++;
        try {
            body.run();
        } catch (Throwable t) {
            failed++;
            System.out.println("FAIL " + name + ": " + t);
            StackTraceElement[] st = t.getStackTrace();
            for (int i = 0; i < Math.min(4, st.length); i++) {
                System.out.println("    at " + st[i]);
            }
        }
    }

    static void eq(Object want, Object got, String what) {
        if (want == null ? got != null : !want.equals(got)) {
            throw new AssertionError(what + ": expected <" + want + "> but was <" + got + ">");
        }
    }

    static void yes(boolean v, String what) {
        if (!v) {
            throw new AssertionError(what);
        }
    }

    static byte[] read(File f) throws IOException {
        ByteArrayOutputStream out = new ByteArrayOutputStream();
        FileInputStream in = new FileInputStream(f);
        try {
            byte[] b = new byte[8192];
            int n;
            while ((n = in.read(b)) > 0) {
                out.write(b, 0, n);
            }
        } finally {
            in.close();
        }
        return out.toByteArray();
    }

    static byte[] fixture(String name) throws Exception {
        return read(new File(root, "tests/fixtures/status/" + name + ".json"));
    }

    static byte[] bytes(String s) {
        return s.getBytes(StandardCharsets.UTF_8);
    }

    @SuppressWarnings("unchecked")
    static Map<String, Object> obj(Object o) {
        return (Map<String, Object>) o;
    }

    @SuppressWarnings("unchecked")
    static List<Object> arr(Object o) {
        return (List<Object>) o;
    }

    static byte[] unhex(String h) {
        byte[] b = new byte[h.length() / 2];
        for (int i = 0; i < b.length; i++) {
            b[i] = (byte) Integer.parseInt(h.substring(2 * i, 2 * i + 2), 16);
        }
        return b;
    }

    /** A fixture with a different sequence number (and optionally instance), serialised by this implementation. */
    static byte[] message(String name, long seq, String instance) throws Exception {
        Map<String, Object> m = obj(Json.parse(fixture(name)));
        m.put("seq", BigInteger.valueOf(seq));
        if (instance != null) {
            obj(m.get("app")).put("instance", instance);
        }
        return bytes(Json.write(m));
    }

    static byte[] frame(int type, byte[] payload) {
        byte[] f = new byte[8 + payload.length + 4];
        f[0] = 'C';
        f[1] = 'D';
        f[2] = 1;
        f[3] = (byte) type;
        f[4] = (byte) (payload.length >>> 24);
        f[5] = (byte) (payload.length >>> 16);
        f[6] = (byte) (payload.length >>> 8);
        f[7] = (byte) payload.length;
        System.arraycopy(payload, 0, f, 8, payload.length);
        CRC32 c = new CRC32();
        c.update(f, 2, 6 + payload.length);
        long v = c.getValue();
        f[f.length - 4] = (byte) (v >>> 24);
        f[f.length - 3] = (byte) (v >>> 16);
        f[f.length - 2] = (byte) (v >>> 8);
        f[f.length - 1] = (byte) v;
        return f;
    }

    static byte[] notice(String link, String detail) {
        return frame(2, bytes("{\"link\":\"" + link + "\",\"detail\":\"" + detail + "\"}"));
    }

    // ---------------------------------------------------------------------------------------------
    public static void main(String[] args) throws Exception {
        root = new File(args.length > 0 ? args[0] : ".");
        jsonTests();
        frameVectorTests();
        parityTests();
        receiverTests();
        watchdogTests();
        linkTests();
        presenterTests();
        DedicatedTests.run();
        System.out.println((run - failed) + " passed, " + failed + " failed of " + run);
        System.exit(failed == 0 ? 0 : 1);
    }

    // -- stuck accessory reader (hardware defect D1) ---------------------------------------------------
    /** A reader whose liveness the test controls: the real one is a thread blocked in the kernel's acc_read. */
    static final class FakeReader implements ReaderWatchdog.Alive {
        boolean alive = true;

        public boolean isAlive() {
            return alive;
        }
    }

    static void watchdogTests() {
        test("watchdog: nothing was closed, nothing to recover", new Body() {
            public void run() {
                ReaderWatchdog w = new ReaderWatchdog();
                yes(!w.overdue(0), "fresh");
                yes(!w.overdue(1000000), "fresh, much later");
                w.closing(null, 5);
                yes(!w.overdue(1000000), "no reader at all");
            }
        });
        test("watchdog: a reader that has already ended is never a problem", new Body() {
            public void run() {
                ReaderWatchdog w = new ReaderWatchdog();
                FakeReader r = new FakeReader();
                r.alive = false;
                w.closing(r, 100);
                yes(!w.overdue(100 + ReaderWatchdog.GRACE_MS * 10), "dead reader");
            }
        });
        test("watchdog: a closed reader gets the whole grace period, then the process must restart", new Body() {
            public void run() {
                ReaderWatchdog w = new ReaderWatchdog();
                FakeReader r = new FakeReader();
                w.closing(r, 1000);
                yes(!w.overdue(1000), "just closed");
                yes(!w.overdue(1000 + ReaderWatchdog.GRACE_MS - 1), "one millisecond early");
                yes(w.overdue(1000 + ReaderWatchdog.GRACE_MS), "grace elapsed, the reader is still blocked");
                yes(w.overdue(1000 + ReaderWatchdog.GRACE_MS * 5), "and stays overdue");
            }
        });
        test("watchdog: a reader that ends inside the grace period cancels the restart for good", new Body() {
            public void run() {
                ReaderWatchdog w = new ReaderWatchdog();
                FakeReader r = new FakeReader();
                w.closing(r, 0);
                r.alive = false;
                yes(!w.overdue(ReaderWatchdog.GRACE_MS + 1), "it ended");
                r.alive = true;                     // a thread object never revives; the state must not either
                yes(!w.overdue(ReaderWatchdog.GRACE_MS * 3), "cleared");
            }
        });
        test("watchdog: repeated close events do not extend the deadline", new Body() {
            public void run() {
                ReaderWatchdog w = new ReaderWatchdog();
                FakeReader r = new FakeReader();
                w.closing(r, 0);
                w.closing(r, ReaderWatchdog.GRACE_MS - 10);     // detach broadcast, then the reader-ended path, then open()
                yes(w.overdue(ReaderWatchdog.GRACE_MS), "measured from the first close");
            }
        });
        test("watchdog: clear forgets the reader", new Body() {
            public void run() {
                ReaderWatchdog w = new ReaderWatchdog();
                FakeReader r = new FakeReader();
                w.closing(r, 0);
                w.clear();
                yes(!w.overdue(ReaderWatchdog.GRACE_MS * 4), "cleared");
            }
        });
    }

    // -- JSON -----------------------------------------------------------------------------------------
    static String kind(String json) {
        try {
            Json.parse(bytes(json));
            return "ok";
        } catch (Json.JsonException e) {
            return e.kind;
        }
    }

    static void jsonTests() {
        test("json accepts what json.loads accepts", new Body() {
            public void run() throws Exception {
                eq("ok", kind(" {\"a\": [1, -0, 2.5e3, true, false, null, \"\\u00e9\\ud83d\\ude00\\/\"]} \n"), "valid");
                eq("ok", kind("[]"), "empty array");
                eq("ok", kind("\"x\""), "scalar");
                eq(BigInteger.ZERO, Json.parse(bytes("-0")), "negative zero is the integer 0");
                eq(new BigInteger("1" + "0".repeat(400)), Json.parse(bytes("1" + "0".repeat(400))), "huge integer");
                eq(Double.valueOf(Double.POSITIVE_INFINITY), Json.parse(bytes("1e999")), "overflowing real");
                eq("b", obj(Json.parse(bytes("{\"a\":\"a\",\"a\":\"b\"}"))).get("a"), "last duplicate wins");
            }
        });
        test("json rejects what json.loads rejects, with the reference's reason", new Body() {
            public void run() throws Exception {
                for (String bad : new String[] {"", "{", "[1,]", "{\"a\":1,}", "01", "1.", ".5", "+1", "'a'", "\"\\x\"", "\"a\nb\"",
                        "{\"a\" 1}", "[1 2]", "tru", "{} x", "\"\\u12g4\"", "\uFEFF{}", "-"}) {
                    eq("JSONDecodeError", kind(bad), "<" + bad + ">");
                }
                for (String c : new String[] {"NaN", "Infinity", "-Infinity", "[NaN]", "{\"a\": -Infinity}"}) {
                    eq("ValueError", kind(c), c);
                }
                eq("RecursionError", kind("[".repeat(20000)), "deep nesting");
                try {
                    Json.parse(new byte[] {(byte) 0xff, '{', '}'});
                    yes(false, "invalid UTF-8 must fail");
                } catch (Json.JsonException e) {
                    eq("UnicodeDecodeError", e.kind, "bad utf-8");
                }
            }
        });
        test("json round trip through the test serialiser", new Body() {
            public void run() throws Exception {
                Object o = Json.parse(bytes("{\"a\":[1,2.5,\"\u00e9\u266b\ud83c\udfb5\",null,true],\"b\":{}}"));
                eq(o, Json.parse(bytes(Json.write(o))), "round trip");
            }
        });
    }

    // -- frames ---------------------------------------------------------------------------------------
    static void frameVectorTests() {
        test("frame vectors from the Python reference parser", new Body() {
            public void run() throws Exception {
                Map<String, Object> vectors = obj(Json.parse(read(new File(root, "tests/fixtures/display/frames.json"))));
                yes(vectors.size() >= 10, "vectors present");
                for (Map.Entry<String, Object> v : vectors.entrySet()) {
                    FrameParser p = new FrameParser();
                    List<String> got = new ArrayList<String>();
                    for (Object chunk : arr(obj(v.getValue()).get("chunks"))) {
                        byte[] b = unhex((String) chunk);
                        for (FrameParser.Event e : p.feed(b, 0, b.length)) {
                            got.add(describe(e));
                        }
                    }
                    List<String> want = new ArrayList<String>();
                    for (Object e : arr(obj(v.getValue()).get("events"))) {
                        List<Object> ev = arr(e);
                        String kindName = (String) ev.get(0);
                        want.add(kindName.equals("error") ? "error:" + ev.get(1)
                                : kindName.equals("unsupported") ? "unsupported:" + ev.get(1)
                                : "frame:" + ev.get(1) + ":" + ev.get(2));
                    }
                    eq(want, got, v.getKey());
                }
            }
        });
        test("arbitrary read boundaries yield the same frames", new Body() {
            public void run() throws Exception {
                byte[] a = frame(1, fixture("state_ready")), b = notice("stale", "no fresh heartbeat from Cue");
                byte[] stream = new byte[a.length + b.length];
                System.arraycopy(a, 0, stream, 0, a.length);
                System.arraycopy(b, 0, stream, a.length, b.length);
                for (int cut = 1; cut < stream.length; cut++) {
                    FrameParser p = new FrameParser();
                    List<FrameParser.Event> out = new ArrayList<FrameParser.Event>(p.feed(stream, 0, cut));
                    byte[] rest = new byte[stream.length - cut];
                    System.arraycopy(stream, cut, rest, 0, rest.length);
                    out.addAll(p.feed(rest, 0, rest.length));
                    eq(2, out.size(), "frames at cut " + cut);
                    eq(1, out.get(0).type, "first type");
                    eq(2, out.get(1).type, "second type");
                }
            }
        });
        test("a garbage flood stays bounded and a real frame still gets through", new Body() {
            public void run() throws Exception {
                FrameParser p = new FrameParser();
                byte[] junk = new byte[4096];
                java.util.Arrays.fill(junk, (byte) 0xaa);
                for (int i = 0; i < 300; i++) {
                    p.feed(junk, 0, junk.length);
                }
                byte[] f = frame(2, bytes("{\"link\":\"waiting\",\"detail\":\"x\"}"));
                int frames = 0;
                for (FrameParser.Event e : p.feed(f, 0, f.length)) {
                    frames += "frame".equals(e.kind) ? 1 : 0;
                }
                eq(1, frames, "frame after garbage");
            }
        });
    }

    static String describe(FrameParser.Event e) {
        if ("error".equals(e.kind)) {
            return "error:" + e.code;
        }
        if ("unsupported".equals(e.kind)) {
            return "unsupported:" + e.type;
        }
        StringBuilder h = new StringBuilder();
        for (byte b : e.payload) {
            h.append(String.format("%02x", b & 0xff));
        }
        return "frame:" + e.type + ":" + h;
    }

    // -- parity with the Python reference -----------------------------------------------------------
    static byte[] build(Map<String, Object> in, byte[] last) throws Exception {
        if (in.containsKey("fixture")) {
            return fixture((String) in.get("fixture"));
        }
        if (in.containsKey("base")) {
            Map<String, Object> tree = obj(Json.parse(fixture((String) in.get("base"))));
            Object patch = in.get("patch");
            if (patch != null) {
                for (Object op : arr(patch)) {
                    List<Object> o = arr(op);
                    String[] keys = ((String) o.get(1)).split("\\.");
                    Object node = tree;
                    for (int i = 0; i < keys.length - 1; i++) {
                        node = node instanceof Map ? obj(node).get(keys[i]) : null;
                    }
                    if (!(node instanceof Map)) {
                        continue;
                    }
                    if ("del".equals(o.get(0))) {
                        obj(node).remove(keys[keys.length - 1]);
                    } else {
                        obj(node).put(keys[keys.length - 1], o.get(2));
                    }
                }
            }
            if (in.containsKey("seq")) {
                tree.put("seq", in.get("seq"));
            }
            if (in.containsKey("instance")) {
                obj(tree.get("app")).put("instance", in.get("instance"));
            }
            return bytes(Json.write(tree));
        }
        if (in.containsKey("raw")) {
            return bytes((String) in.get("raw"));
        }
        if (in.containsKey("raw_hex")) {
            return unhex((String) in.get("raw_hex"));
        }
        if (in.containsKey("oversize")) {
            return bytes("{" + " ".repeat(((BigInteger) in.get("oversize")).intValue()) + "}");
        }
        if (in.containsKey("none")) {
            return null;
        }
        if (in.containsKey("dup")) {
            return last;
        }
        throw new IllegalArgumentException(in.toString());
    }

    static final int[] CHUNKS = {100000, 1, 7, 64, 1000};

    static void parityTests() {
        test("the Android decisions equal the Python reference on every golden scenario", new Body() {
            public void run() throws Exception {
                Map<String, Object> doc = obj(Json.parse(read(new File(root, "tests/fixtures/display/parity.json"))));
                List<Object> scenarios = arr(doc.get("scenarios"));
                yes(scenarios.size() > 150, "scenarios present: " + scenarios.size());
                int steps = 0;
                List<String> problems = new ArrayList<String>();
                for (Object sc : scenarios) {
                    Map<String, Object> scenario = obj(sc);
                    StatusLink link = new StatusLink();
                    Receiver rx = new Receiver(0);                   // the same scenario through the real receive pipeline
                    int gen = rx.connect();
                    byte[] last = null;
                    for (Object st : arr(scenario.get("steps"))) {
                        Map<String, Object> step = obj(st);
                        Map<String, Object> input = obj(step.get("input"));
                        long now = Math.round(((Number) number(step.get("at"))).doubleValue() * 1000);
                        byte[] raw = build(input, last);
                        boolean dup = input.containsKey("dup");
                        if (!dup) {
                            last = raw;
                        }
                        StatusLink.View judged = dup ? link.evaluate(now) : null;
                        StatusLink.View v = link.update(raw, now);
                        steps++;
                        String where = scenario.get("name") + " @" + step.get("at");
                        compare(obj(step.get("expect")), v, where, problems);
                        StatusLink.View piped;
                        if (raw == null || raw.length == 0 || raw.length > 32768) {
                            piped = rx.linkForTest().update(raw, now);   // no wire form: file vanished, empty, oversize (the adapter never frames these)
                        } else {
                            feed(rx, gen, frame(1, raw), CHUNKS[(steps) % CHUNKS.length], now);
                            piped = rx.view();
                        }
                        compare(obj(step.get("expect")), piped, where + " [receiver pipeline]", problems);
                        if (dup && judged != null && !judged.link.equals(v.link)) {
                            problems.add(where + ": evaluate() disagrees with update(duplicate): " + judged.link + " vs " + v.link);
                        }
                    }
                }
                yes(problems.isEmpty(), problems.size() + " mismatches of " + steps + " steps; first: "
                        + (problems.isEmpty() ? "" : problems.subList(0, Math.min(8, problems.size()))));
            }
        });
    }

    static Number number(Object o) {
        return o instanceof BigInteger ? Double.valueOf(((BigInteger) o).doubleValue()) : (Number) o;
    }

    static void compare(Map<String, Object> want, StatusLink.View v, String where, List<String> problems) {
        List<String> diffs = new ArrayList<String>();
        if (!want.get("link").equals(v.link)) {
            diffs.add("link " + want.get("link") + " / " + v.link);
        }
        if (!want.get("headline").equals(v.assessment.headline)) {
            diffs.add("headline " + want.get("headline") + " / " + v.assessment.headline);
        }
        if (!want.get("level").equals(v.assessment.level)) {
            diffs.add("level " + want.get("level") + " / " + v.assessment.level);
        }
        if (want.get("note") == null ? v.note != null : !want.get("note").equals(v.note)) {
            diffs.add("note <" + want.get("note") + "> / <" + v.note + ">");
        }
        Object age = want.get("age");
        if (age == null ? v.ageMs != null : (v.ageMs == null || Math.abs(number(age).doubleValue() - v.ageMs / 1000.0) > 1e-9)) {
            diffs.add("age " + age + " / " + v.ageMs);
        }
        List<String> wantIssues = new ArrayList<String>(), gotIssues = new ArrayList<String>();
        for (Object i : arr(want.get("issues"))) {
            wantIssues.add(String.valueOf(arr(i)));
        }
        for (Readiness.Issue i : v.assessment.issues) {
            gotIssues.add("[" + i.severity + ", " + i.area + ", " + i.text + "]");
        }
        if (!wantIssues.equals(gotIssues)) {
            diffs.add("issues " + wantIssues + " / " + gotIssues);
        }
        Object payload = want.get("payload");
        if (payload == null ? v.payload != null : v.payload == null) {
            diffs.add("payload presence");
        } else if (payload != null) {
            Map<String, Object> pw = obj(payload);
            Map<String, Object> app = obj(v.payload.get("app"));
            if (!pw.get("instance").equals(app.get("instance")) || !pw.get("seq").equals(v.payload.get("seq"))
                    || !pw.get("state").equals(obj(v.payload.get("playback")).get("state"))) {
                diffs.add("payload identity");
            }
            List<String> wantLines = new ArrayList<String>();
            for (Object l : arr(want.get("setlist"))) {
                wantLines.add((String) l);
            }
            if (!wantLines.equals(Readiness.setlistStatus(v.payload))) {
                diffs.add("setlist lines " + wantLines + " / " + Readiness.setlistStatus(v.payload));
            }
        }
        if (!diffs.isEmpty()) {
            problems.add(where + ": " + diffs);
        }
    }

    // -- receiver: bytes to presentation, the whole pipeline ---------------------------------------------
    static byte[] cat(byte[]... parts) {
        int n = 0;
        for (byte[] p : parts) {
            n += p.length;
        }
        byte[] out = new byte[n];
        int at = 0;
        for (byte[] p : parts) {
            System.arraycopy(p, 0, out, at, p.length);
            at += p.length;
        }
        return out;
    }

    /** Feed bytes in reads of at most `chunk` bytes, all at time `at`. True if anything was applied. */
    static boolean feed(Receiver rx, int gen, byte[] data, int chunk, long at) {
        boolean applied = false;
        for (int i = 0; i < data.length; i += chunk) {
            int n = Math.min(chunk, data.length - i);
            byte[] part = new byte[n];
            System.arraycopy(data, i, part, 0, n);
            applied |= rx.onBytes(gen, part, n, at);
        }
        return applied;
    }

    static String sig(StatusLink.View v) {
        return v.link + "|" + v.assessment.headline + "|" + v.note + "|" + (v.payload == null ? "-" : String.valueOf(v.payload.get("seq")));
    }

    static void receiverTests() {
        test("sequence 12 then 11 in ONE read: 12 stays accepted, 11 is not adopted", new Body() {
            public void run() throws Exception {
                Receiver rx = new Receiver(0);
                int g = rx.connect();
                feed(rx, g, frame(1, message("state_ready", 10, null)), 100000, 1000);
                byte[] both = cat(frame(1, message("state_playing", 12, null)), frame(1, message("state_ready", 11, null)));
                yes(rx.onBytes(g, both, both.length, 1100), "applied");
                StatusLink.View v = rx.view();
                eq(BigInteger.valueOf(12), v.payload.get("seq"), "12 kept");
                eq("playing", obj(v.payload.get("playback")).get("state"), "PLAYING kept");
            }
        });
        test("an invalid notice between 12 and an older 11 is honoured; only a newer sequence recovers", new Body() {
            public void run() throws Exception {
                Receiver rx = new Receiver(0);
                int g = rx.connect();
                feed(rx, g, frame(1, message("state_ready", 10, null)), 100000, 1000);
                byte[] mix = cat(frame(1, message("state_playing", 12, null)), notice("invalid", "bad"), frame(1, message("state_ready", 11, null)));
                rx.onBytes(g, mix, mix.length, 1100);
                eq(StatusLink.INVALID, rx.view().link, "the older message does not undo the invalid state");
                byte[] same = frame(1, message("state_playing", 12, null));
                rx.onBytes(g, same, same.length, 1200);
                eq(StatusLink.INVALID, rx.view().link, "a repeated 12 does not recover either");
                byte[] newer = frame(1, message("state_ready", 13, null));
                rx.onBytes(g, newer, newer.length, 1300);
                eq(StatusLink.LIVE, rx.view().link, "an advancing sequence recovers");
                eq(BigInteger.valueOf(13), rx.view().payload.get("seq"), "13");
            }
        });
        test("several messages and an application-instance change in one read are applied in order", new Body() {
            public void run() throws Exception {
                Receiver rx = new Receiver(0);
                int g = rx.connect();
                byte[] mix = cat(frame(1, message("state_ready", 50, "inst-a")), frame(1, message("state_playing", 51, "inst-a")),
                        frame(1, message("state_ready", 3, "inst-b")), frame(1, message("state_playing", 2, "inst-b")));
                rx.onBytes(g, mix, mix.length, 500);
                StatusLink.View v = rx.view();
                eq(BigInteger.valueOf(3), v.payload.get("seq"), "the new instance wins with its own lower sequence");
                eq("inst-b", obj(v.payload.get("app")).get("instance"), "instance");
            }
        });
        test("the final state does not depend on the USB read boundaries", new Body() {
            public void run() throws Exception {
                byte[] stream = cat(frame(1, message("state_ready", 10, "a")), frame(1, message("state_playing", 12, "a")),
                        notice("stale", "x"), frame(1, message("state_ready", 11, "a")), garbage(), frame(2, bytes("{}")),
                        frame(1, message("state_ready", 1, "b")), notice("invalid", "bad"), frame(1, message("state_playing", 2, "b")),
                        frame(1, message("state_playing", 2, "b")), frame(1, message("state_ready", 1, "b")));
                String want = null;
                int[] sizes = {1, 2, 3, 5, 7, 13, 64, 255, 1000, 100000};
                for (int size : sizes) {
                    Receiver rx = new Receiver(0);
                    int g = rx.connect();
                    feed(rx, g, stream, size, 1000);
                    String got = sig(rx.view()) + "|" + rx.unsupportedFrames + "|" + rx.ignoredNotices;   // (resync error counts depend on the boundaries)
                    if (want == null) {
                        want = got;
                    }
                    eq(want, got, "read size " + size);
                }
                yes(want.startsWith("live|"), "ended live on the last accepted message: " + want);
            }
        });
        test("a duplicate never refreshes freshness; a reordered message never replaces newer state", new Body() {
            public void run() throws Exception {
                Receiver rx = new Receiver(0);
                int g = rx.connect();
                byte[] m = frame(1, message("state_ready", 5, null));
                rx.onBytes(g, m, m.length, 1000);
                for (int t = 1200; t <= 3200; t += 400) {   // the duplicate keeps arriving; the age keeps growing
                    rx.onBytes(g, m, m.length, t);
                }
                eq(StatusLink.STALE, rx.view().link, "duplicates cannot keep the state alive");
                byte[] older = frame(1, message("state_playing", 4, null));
                rx.onBytes(g, older, older.length, 3300);
                eq(BigInteger.valueOf(5), rx.view().payload.get("seq"), "older message ignored");
                eq(StatusLink.STALE, rx.view().link, "and not refreshed by it either");
            }
        });
        test("a fast producer and a slow screen: the screen sees the latest view, nothing queues, the state is exact", new Body() {
            public void run() throws Exception {
                Receiver rx = new Receiver(0);
                int g = rx.connect();
                long at = 0;
                for (int seq = 1; seq <= 2000; seq++) {      // the UI thread never runs in between
                    byte[] f = frame(1, message(seq % 2 == 0 ? "state_ready" : "state_playing", seq, null));
                    at += 1;
                    rx.onBytes(g, f, f.length, at);
                    if (seq % 7 == 0) {                      // reordered and duplicated traffic mixed in
                        byte[] old = frame(1, message("state_ready", seq - 3, null));
                        rx.onBytes(g, old, old.length, at);
                        rx.onBytes(g, f, f.length, at);
                    }
                }
                eq(BigInteger.valueOf(2000), rx.view().payload.get("seq"), "latest");
                eq(StatusLink.LIVE, rx.view().link, "live");
                yes(rx.framingErrors == 0, "no framing errors");
            }
        });
        test("an obsolete reader can neither deliver data nor end the current connection", new Body() {
            public void run() throws Exception {
                Receiver rx = new Receiver(0);
                int old = rx.connect();
                feed(rx, old, frame(1, message("state_ready", 1, null)), 100000, 100);
                int now = rx.connect();                       // replugged: a new connection delivers valid state
                feed(rx, now, frame(1, message("state_playing", 7, null)), 100000, 200);
                eq(BigInteger.valueOf(7), rx.view().payload.get("seq"), "current state");
                yes(!feed(rx, old, frame(1, message("state_ready", 99, null)), 100000, 300), "the old reader's data is ignored");
                yes(!rx.readerEnded(old, 400), "the old reader's end is ignored");
                eq(BigInteger.valueOf(7), rx.view().payload.get("seq"), "still the current state");
                yes(rx.isOpen(), "the current connection is untouched");
                yes(rx.readerEnded(now, 500), "the current reader's end is honoured");
                yes(!rx.view().assessment.headline.equals("READY"), "after the end nothing is READY");
            }
        });
        test("detach and reattach: a previous READY is not current, and old reader data cannot revive it", new Body() {
            public void run() throws Exception {
                Receiver rx = new Receiver(0);
                int g = rx.connect();
                feed(rx, g, frame(1, message("state_ready", 1, null)), 100000, 100);
                eq("READY", rx.view().assessment.headline, "ready");
                rx.end(200);
                eq(StatusLink.STALE, rx.view().link, "stale at once");
                feed(rx, g, frame(1, message("state_ready", 2, null)), 100000, 250);
                eq(StatusLink.STALE, rx.view().link, "late data from the closed connection is ignored");
                rx.end(300);
                rx.end(310);                                  // idempotent
                for (int i = 0; i < 50; i++) {                // repeated attach / detach cycles
                    int h = rx.connect();
                    rx.end(400 + i);
                    feed(rx, h, frame(1, message("state_ready", 100 + i, null)), 100000, 500 + i);
                }
                yes(!rx.view().assessment.headline.equals("READY"), "never READY across empty cycles");
                int fresh = rx.connect();
                feed(rx, fresh, frame(1, message("state_ready", 200, null)), 100000, 1000);
                eq("READY", rx.view().assessment.headline, "a real new connection works");
            }
        });
        test("damaged, unsupported and malformed input never reaches the screen as state", new Body() {
            public void run() throws Exception {
                Receiver rx = new Receiver(0);
                int g = rx.connect();
                byte[] f = frame(1, message("state_ready", 3, null));
                f[40] ^= 0x55;
                yes(!rx.onBytes(g, f, f.length, 1), "crc failure applies nothing");
                yes(rx.framingErrors > 0, "counted");
                byte[] unknown = frame(9, bytes("abc"));
                yes(!rx.onBytes(g, unknown, unknown.length, 2), "unknown type");
                eq(1, rx.unsupportedFrames, "unsupported counted");
                byte[] badNotice = frame(2, bytes("{\"link\":\"live\",\"detail\":\"x\"}"));
                yes(!rx.onBytes(g, badNotice, badNotice.length, 3), "notice with an unknown link is ignored");
                eq(1, rx.ignoredNotices, "ignored notice counted");
                byte[] malformed = frame(1, bytes("not json at all"));
                yes(rx.onBytes(g, malformed, malformed.length, 4), "a CRC-valid but malformed status is applied as INVALID");
                eq(StatusLink.INVALID, rx.view().link, "malformed status is INVALID");
                yes(rx.view().payload == null, "nothing to show");
            }
        });
        test("a host speaking another link version is reported as incompatible", new Body() {
            public void run() throws Exception {
                Receiver rx = new Receiver(0);
                int g = rx.connect();
                byte[] f = frame(1, message("state_ready", 3, null));
                f[2] = 2;
                rx.onBytes(g, f, f.length, 1);
                eq(StatusLink.INCOMPATIBLE, rx.view().link, "version");
            }
        });
        test("notices carry the host verdict", new Body() {
            public void run() throws Exception {
                Receiver rx = new Receiver(0);
                int g = rx.connect();
                byte[] f = notice("invalid", "not valid JSON: JSONDecodeError");
                rx.onBytes(g, f, f.length, 100);
                eq(StatusLink.INVALID, rx.view().link, "invalid notice");
                eq("INVALID STATUS", rx.view().assessment.headline, "headline");
            }
        });
    }

    static byte[] garbage() {
        byte[] g = new byte[300];
        new java.util.Random(7).nextBytes(g);
        for (int i = 0; i < g.length; i++) {
            if (g[i] == 'C') {
                g[i] = 'x';                                   // no accidental magic: the resync result stays deterministic
            }
        }
        return g;
    }

    // -- the receiver's own freshness and disconnect behaviour ----------------------------------------
    static void linkTests() {
        test("never ready without a live message; ready then silence becomes connection lost", new Body() {
            public void run() throws Exception {
                StatusLink link = new StatusLink();
                eq("WAITING FOR CUE", link.evaluate(0).assessment.headline, "before anything");
                StatusLink.View v = link.update(message("state_ready", 1, null), 1000);
                eq("READY", v.assessment.headline, "live");
                eq("READY", link.evaluate(3000).assessment.headline, "exactly 2.0 s is still live");
                v = link.evaluate(3001);
                eq("CONNECTION LOST", v.assessment.headline, "after 2 s");
                eq(Readiness.NOT_READY, v.assessment.level, "never ready when stale");
                yes(v.payload != null, "the last known state may be shown, labelled");
                eq(StatusLink.STALE, v.link, "stale");
            }
        });
        test("freshness uses only the receiver's clock, never the publisher's timestamp", new Body() {
            public void run() throws Exception {
                StatusLink link = new StatusLink();
                StatusLink.View v = link.update(fixture("state_ready"), 5);         // fixture mono is 1000 s, receiver clock is 5 ms
                eq(StatusLink.LIVE, v.link, "a remote receiver ignores mono");
                v = link.update(fixture("state_ready"), 100000);                    // same seq again, long after: not refreshed
                eq(StatusLink.STALE, v.link, "a duplicate does not refresh freshness");
            }
        });
        test("duplicates and reordered messages never replace or refresh", new Body() {
            public void run() throws Exception {
                StatusLink link = new StatusLink();
                link.update(message("state_ready", 10, null), 0);
                link.update(message("state_playing", 11, null), 250);
                StatusLink.View v = link.update(message("state_ready", 10, null), 500);
                eq("PLAYING", v.assessment.headline, "old message ignored");
                v = link.update(message("state_ready", 11, null), 2300);
                eq(StatusLink.STALE, v.link, "equal sequence does not keep it alive");
            }
        });
        test("a new application instance is adopted at once with a lower sequence", new Body() {
            public void run() throws Exception {
                StatusLink link = new StatusLink();
                link.update(message("state_playing", 90, "a".repeat(32)), 0);
                StatusLink.View v = link.update(message("state_ready", 1, "b".repeat(32)), 100);
                eq("READY", v.assessment.headline, "new instance");
                eq("new application instance", v.note, "note");
            }
        });
        test("USB disconnect: a previously received READY is never shown as current", new Body() {
            public void run() throws Exception {
                StatusLink link = new StatusLink();
                link.update(message("state_ready", 1, null), 0);
                StatusLink.View v = link.disconnected(100);
                eq(StatusLink.STALE, v.link, "stale at once, not after 2 s");
                eq("CONNECTION LOST", v.assessment.headline, "headline");
                eq("USB link to Cue lost", v.note, "note");
                eq(StatusLink.STALE, link.evaluate(150).link, "stays lost");
                v = link.update(message("state_ready", 2, null), 300);
                eq(StatusLink.LIVE, v.link, "recovers on the next advancing message");
                eq(StatusLink.WAITING, new StatusLink().disconnected(0).link, "never connected: waiting");
            }
        });
        test("host notices: stale is immediate, invalid persists then ages into lost", new Body() {
            public void run() throws Exception {
                StatusLink link = new StatusLink();
                link.update(message("state_playing", 1, null), 0);
                StatusLink.View v = link.notice("stale", "no fresh heartbeat from Cue", 300);
                eq("CONNECTION LOST", v.assessment.headline, "stale notice");
                v = link.notice("invalid", "not valid JSON: JSONDecodeError", 400);
                eq("INVALID STATUS", v.assessment.headline, "invalid notice");
                yes(v.payload == null, "invalid discards the picture");
                eq("INVALID STATUS", link.evaluate(1500).assessment.headline, "still invalid while notices keep coming");
                eq("CONNECTION LOST", link.evaluate(2500).assessment.headline, "host went silent");
                eq("PLAYING", link.update(message("state_playing", 2, null), 3000).assessment.headline, "a newer sequence restores");
            }
        });
        test("incompatible schema versions are refused", new Body() {
            public void run() throws Exception {
                Map<String, Object> m = obj(Json.parse(fixture("state_ready")));
                m.put("schema_version", BigInteger.valueOf(2));
                StatusLink.View v = new StatusLink().update(bytes(Json.write(m)), 0);
                eq("INCOMPATIBLE STATUS VERSION", v.assessment.headline, "version 2");
            }
        });
        test("shutting down is never an operational-ready indication", new Body() {
            public void run() throws Exception {
                StatusLink link = new StatusLink();
                eq("CUE SHUTTING DOWN", link.update(fixture("shutdown"), 0).assessment.headline, "shutdown");
                eq("CUE SHUTTING DOWN", link.evaluate(60000).assessment.headline, "and stays that way");
            }
        });
    }

    // -- presentation -----------------------------------------------------------------------------------
    static Presenter.Screen screen(String fixture, boolean usb, long now, long at) throws Exception {
        StatusLink link = new StatusLink();
        link.update(fixture(fixture), at);
        return Presenter.present(link.evaluate(now), usb, "");
    }

    static String tile(Presenter.Screen s, String title) {
        for (Presenter.Tile t : s.tiles) {
            if (t.title.equals(title)) {
                return t.value + "/" + t.state;
            }
        }
        return null;
    }

    static void presenterTests() {
        test("ready cue: armed cue, next, position, GO and healthy tiles", new Body() {
            public void run() throws Exception {
                Presenter.Screen s = screen("state_ready", true, 0, 0);
                eq("READY", s.headline, "headline");
                yes(s.current, "current");
                eq("ARMED", s.nowTitle, "title");
                yes(s.nowName.length() > 0 && !s.nowName.equals("NO CUE"), "armed cue named");
                yes(s.position.contains(" / "), "position");
                yes(s.goLine.startsWith("GO: ACCEPTED"), "go: " + s.goLine);
                eq(4, s.tiles.size(), "tiles");
            }
        });
        test("playing: progress and time are shown, with the estimate caveat", new Body() {
            public void run() throws Exception {
                Presenter.Screen s = screen("state_playing", true, 0, 0);
                eq("PLAYING", s.headline, "headline");
                eq("NOW PLAYING", s.nowTitle, "title");
                yes(s.progress > 0.39 && s.progress < 0.41, "progress " + s.progress);
                yes(s.time.contains("0:12 elapsed") && s.time.contains("0:18 left") && s.time.contains("estimate"), s.time);
                yes(s.goLine.startsWith("GO: REFUSED"), s.goLine);
            }
        });
        test("stale: nothing about readiness or GO is presented as current", new Body() {
            public void run() throws Exception {
                Presenter.Screen s = screen("state_ready", true, 5000, 0);
                eq("CONNECTION LOST", s.headline, "headline");
                yes(!s.current, "not current");
                eq("", s.goLine, "GO availability is unknown when stale");
                yes(s.linkLine.contains("NOT current"), s.linkLine);
                for (Presenter.Tile t : s.tiles) {
                    eq("none", t.state, "tile " + t.title + " is not green when stale");
                }
                yes(s.hasState, "last known state is retained for display");
            }
        });
        test("no USB link says so even before any status", new Body() {
            public void run() throws Exception {
                Presenter.Screen s = Presenter.present(new StatusLink().evaluate(0), false, "");
                yes(s.linkLine.startsWith("NO USB LINK TO CUE"), s.linkLine);
                eq("WAITING FOR CUE", s.headline, "headline");
                Presenter.Screen d = Presenter.present(new StatusLink().evaluate(0), false, "USB permission denied");
                yes(d.linkLine.contains("USB permission denied"), d.linkLine);
            }
        });
        test("missing, ambiguous and indeterminate audio are three different statements", new Body() {
            public void run() throws Exception {
                eq("MISSING/bad", tile(screen("audio_missing", true, 0, 0), "AUDIO"), "missing");
                eq("AMBIGUOUS/bad", tile(screen("audio_ambiguous", true, 0, 0), "AUDIO"), "ambiguous");
                eq("UNKNOWN (cannot inspect)/bad", tile(screen("audio_indeterminate", true, 0, 0), "AUDIO"), "indeterminate idle");
                eq("UNKNOWN (cannot inspect)/warn", tile(screen("audio_indeterminate_playing", true, 0, 0), "AUDIO"), "indeterminate playing");
                eq("PLAYING", screen("audio_indeterminate_playing", true, 0, 0).headline, "a running cue is not claimed stopped");
            }
        });
        test("controller, import and setlist problems are shown independently", new Body() {
            public void run() throws Exception {
                Presenter.Screen c = screen("controller_missing", true, 0, 0);
                yes(!tile(c, "CONTROLLER").endsWith("/ok"), "controller flagged: " + tile(c, "CONTROLLER"));
                yes(tile(c, "AUDIO").endsWith("/ok"), "audio unaffected");
                Presenter.Screen f = screen("failed_import_retained", true, 0, 0);
                yes(tile(f, "IMPORT").contains("old setlist kept") && tile(f, "IMPORT").endsWith("/warn"), tile(f, "IMPORT"));
                Presenter.Screen p = screen("pending_setlist", true, 0, 0);
                yes(tile(p, "IMPORT").startsWith("PENDING"), tile(p, "IMPORT"));
                Presenter.Screen e = screen("state_empty", true, 0, 0);
                eq("NO SETLIST", e.headline, "empty");
                eq("NONE/bad", tile(e, "SETLIST"), "no setlist");
            }
        });
        test("startup, shutdown, completion and error", new Body() {
            public void run() throws Exception {
                eq("STARTING UP", screen("startup", true, 0, 0).headline, "startup");
                eq("CUE SHUTTING DOWN", screen("shutdown", true, 0, 0).headline, "shutdown");
                Presenter.Screen c = screen("state_complete", true, 0, 0);
                eq("SET COMPLETE", c.headline, "complete");
                eq("LAST PLAYED", c.nowTitle, "last played cue is not armed");
                eq("END OF SET", c.next, "no next");
                Presenter.Screen e = screen("state_error", true, 0, 0);
                eq("ERROR", e.headline, "error");
                yes(e.issues.get(0).startsWith("ERROR: "), e.issues.get(0));
            }
        });
        test("warnings are listed worst first, bounded, with a count of the rest", new Body() {
            public void run() throws Exception {
                Map<String, Object> m = obj(Json.parse(fixture("state_ready")));
                obj(m.get("audio")).put("missing", Boolean.TRUE);
                obj(m.get("controller")).put("configured", Boolean.TRUE);
                obj(m.get("controller")).put("available", Boolean.FALSE);
                List<Object> w = new ArrayList<Object>();
                for (int i = 0; i < 6; i++) {
                    w.add("storage notice " + i);
                }
                obj(m.get("storage")).put("warnings", w);
                StatusLink link = new StatusLink();
                Presenter.Screen s = Presenter.present(link.update(bytes(Json.write(m)), 0), true, "");
                yes(s.issues.get(0).startsWith("FAIL no USB audio"), s.issues.get(0));
                eq(Presenter.MAX_ISSUES, s.issues.size(), "bounded");
                yes(s.moreIssues > 0, "remainder counted");
            }
        });
        test("the issue area is bounded: the worst lines first, the rest counted, never more than the room", new Body() {
            public void run() throws Exception {
                Presenter.Screen s = new Presenter.Screen();
                for (int i = 0; i < 4; i++) {
                    s.issues.add("issue " + i);
                }
                s.moreIssues = 5;
                java.util.List<String> lines = s.issueLines();
                eq(Presenter.MAX_ISSUE_LINES, lines.size(), "bounded");
                eq("issue 0", lines.get(0), "worst first");
                eq("+ 7 more", lines.get(Presenter.MAX_ISSUE_LINES - 1), "the rest counted, not hidden silently");
                Presenter.Screen t = new Presenter.Screen();
                t.issues.add("a");
                t.issues.add("b");
                t.issues.add("c");
                eq(3, t.issueLines().size(), "exactly the room: all shown");
                t.issues.add("d");
                eq("+ 2 more", t.issueLines().get(2), "one over the room");
            }
        });
        test("file names are made safe to draw", new Body() {
            public void run() throws Exception {
                eq("a?b?c", Presenter.clean("a\u001bb\u202ec", 50), "control and bidi");
                eq("x?y", Presenter.clean("x\u2028y", 50), "line separator");
                eq("\ud83c\udfb5 note", Presenter.clean("\ud83c\udfb5 note", 50), "emoji kept");
                eq("abcd\u2026", Presenter.clean("abcdefgh", 5), "truncated");
                eq("abcde", Presenter.clean("abcde", 5), "exactly at the limit");
                eq("?", Presenter.clean("\ud800", 5), "lone surrogate");
                Presenter.Screen u = screen("unicode_filenames", true, 0, 0);
                yes(u.nowName.length() > 0, "unicode cue name");
            }
        });
        test("clock formatting", new Body() {
            public void run() throws Exception {
                eq("-:--", Presenter.clock(null), "unknown");
                eq("0:00", Presenter.clock(0.0), "zero");
                eq("1:05", Presenter.clock(65.2), "minutes");
                eq("10:00", Presenter.clock(599.6), "rounds");
            }
        });
    }
}
