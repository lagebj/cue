package local.cue.display;

import java.math.BigInteger;
import java.util.ArrayList;
import java.util.List;
import java.util.Locale;
import java.util.Map;

/**
 * Turns the receiver's verdict into the text the screen shows. All wording and every decision about what is
 * "current" is here, away from Android classes, so it is unit-tested on the JVM. The screen draws a Screen and adds
 * nothing of its own: it cannot show READY unless this class says the link is live and the assessment is READY.
 */
final class Presenter {
    /** ok, warn, bad or none (not applicable); always accompanied by a word, never by colour alone. */
    static final class Tile {
        final String title, value, state;

        Tile(String title, String value, String state) {
            this.title = title;
            this.value = value;
            this.state = state;
        }

        String word() {
            return "ok".equals(state) ? "OK" : "warn".equals(state) ? "CHECK" : "bad".equals(state) ? "FAIL" : "-";
        }
    }

    static final class Screen {
        String headline, level, linkLine;
        boolean current;
        boolean hasState;
        String nowTitle = "", nowName = "", engine = "", position = "", next = "", previous = "", time = "", goLine = "";
        double progress = -1;
        final List<Tile> tiles = new ArrayList<Tile>();
        final List<String> issues = new ArrayList<String>();
        int moreIssues;
        String footer = "";
        final List<String> setlistLines = new ArrayList<String>();

        /** At most MAX_ISSUE_LINES lines: the worst issues, then one "+ N more" line standing for everything left over. */
        List<String> issueLines() {
            List<String> out = new ArrayList<String>();
            int total = issues.size() + moreIssues;
            if (total <= MAX_ISSUE_LINES) {
                out.addAll(issues);
                return out;
            }
            for (int i = 0; i < MAX_ISSUE_LINES - 1; i++) {
                out.add(issues.get(i));
            }
            out.add("+ " + (total - (MAX_ISSUE_LINES - 1)) + " more");
            return out;
        }
    }

    static final int MAX_ISSUES = 4;
    /** Lines the screen has room for beneath the tiles; the most severe come first, the rest are counted, never clipped. */
    static final int MAX_ISSUE_LINES = 3;

    private Presenter() {
    }

    /** Text safe to draw: control, format, separator, private-use, unassigned and lone surrogate characters become '?'. */
    static String clean(Object v, int limit) {
        String s = String.valueOf(v);
        StringBuilder b = new StringBuilder();
        int count = 0;
        for (int i = 0; i < s.length(); ) {
            int cp = s.codePointAt(i);
            i += Character.charCount(cp);
            int t = Character.getType(cp);
            boolean bad = t == Character.CONTROL || t == Character.FORMAT || t == Character.SURROGATE || t == Character.PRIVATE_USE
                    || t == Character.UNASSIGNED || t == Character.LINE_SEPARATOR || t == Character.PARAGRAPH_SEPARATOR;
            b.appendCodePoint(bad ? '?' : cp);
            count++;
        }
        String out = b.toString();
        if (count <= limit) {
            return out;
        }
        return out.substring(0, out.offsetByCodePoints(0, limit - 1)) + "\u2026";
    }

    static String clock(Double seconds) {
        if (seconds == null) {
            return "-:--";
        }
        long s = Math.round(seconds);
        return (s / 60) + ":" + (s % 60 < 10 ? "0" : "") + (s % 60);
    }

    private static Double dbl(Object o) {
        return o == null ? null : o instanceof BigInteger ? Double.valueOf(((BigInteger) o).doubleValue()) : (Double) o;
    }

    private static String worst(Readiness.Assessment a, String... areas) {
        String state = "ok";
        for (Readiness.Issue i : a.issues) {
            for (String area : areas) {
                if (i.area.equals(area)) {
                    if ("blocking".equals(i.severity)) {
                        return "bad";
                    }
                    if ("warning".equals(i.severity)) {
                        state = "warn";
                    }
                }
            }
        }
        return state;
    }

    static Screen present(StatusLink.View view, boolean usbConnected, String usbNote) {
        Screen s = new Screen();
        Readiness.Assessment a = view.assessment;
        boolean live = StatusLink.LIVE.equals(view.link);
        s.headline = a.headline;
        s.level = a.level;
        s.current = live;
        if (!usbConnected && !live) {
            s.linkLine = "NO USB LINK TO CUE" + (usbNote != null && !usbNote.isEmpty() ? " (" + usbNote + ")" : "") + (view.payload != null ? " - showing the last known state, NOT current" : "");
        } else if (live) {
            s.linkLine = "LINK LIVE" + (view.ageMs != null ? "  " + StatusLink.seconds(Math.max(0, view.ageMs)) + " s" : "");
        } else if (StatusLink.SHUTDOWN.equals(view.link)) {
            s.linkLine = "CUE IS SHUTTING DOWN";
        } else {
            s.linkLine = view.assessment.headline + (view.note != null ? " - " + clean(view.note, 80) : "")
                    + (view.payload != null ? " - last known state, NOT current" : "");
        }
        if (view.payload == null) {
            for (Readiness.Issue i : a.issues) {
                s.issues.add(clean(i.text, 160));
            }
            s.footer = "";
            return s;
        }
        s.hasState = true;
        Map<String, Object> p = view.payload;
        Map<String, Object> pb = Readiness.map(p.get("playback")), sl = Readiness.map(p.get("setlist")),
                imp = Readiness.map(p.get("import")), au = Readiness.map(p.get("audio")),
                co = Readiness.map(p.get("controller")), app = Readiness.map(p.get("app"));
        String state = (String) pb.get("state");
        Object position = pb.get("position");
        boolean complete = "complete".equals(state), playing = "playing".equals(state);
        s.nowTitle = complete ? "LAST PLAYED" : playing || "starting".equals(state) || "stopping".equals(state) ? "NOW PLAYING" : "ARMED";
        s.nowName = position == null ? "NO CUE" : clean(pb.get("filename"), 200);
        s.position = position == null ? "" : position + " / " + pb.get("total");
        s.engine = state.toUpperCase(Locale.ROOT) + (pb.get("session") != null ? " (session " + pb.get("session") + ")" : "");
        s.next = pb.get("next_filename") == null ? (complete ? "END OF SET" : "-") : clean(pb.get("next_filename"), 200);
        s.previous = pb.get("previous_filename") == null ? "-" : clean(pb.get("previous_filename"), 200);
        Double progress = dbl(pb.get("progress"));
        if (progress != null && ("playing".equals(state) || "starting".equals(state) || "stopping".equals(state) || complete)) {
            s.progress = Math.max(0, Math.min(1, progress));
            s.time = clock(dbl(pb.get("elapsed"))) + " elapsed   " + clock(dbl(pb.get("remaining"))) + " left   (estimate)";
        }
        Map<String, Object> go = Readiness.map(pb.get("go"));
        s.goLine = !live ? "" : Readiness.truthy(go.get("available")) ? "GO: ACCEPTED" : "GO: REFUSED - " + clean(Readiness.orElse(go.get("reason"), "no reason given"), 120);
        if (pb.get("error") != null && "error".equals(state)) {
            s.issues.add("ERROR: " + clean(pb.get("error"), 160));
        }

        String audio;
        if (Readiness.truthy(au.get("indeterminate"))) {
            audio = "UNKNOWN (cannot inspect)";
        } else if (Readiness.truthy(au.get("missing"))) {
            audio = "MISSING";
        } else if (Readiness.truthy(au.get("ambiguous"))) {
            audio = "AMBIGUOUS";
        } else if ("unknown".equals(au.get("state"))) {
            audio = "NOT DETERMINED";
        } else if (Readiness.truthy(au.get("null_output"))) {
            audio = "NULL OUTPUT";
        } else {
            audio = "FOUND" + (au.get("interface") != null ? " " + clean(au.get("interface"), 24) : "");
        }
        s.tiles.add(new Tile("AUDIO", audio, worst(a, "audio")));
        String controller;
        String cstate = "ok";
        if (!Readiness.truthy(co.get("configured"))) {
            controller = "NOT CONFIGURED";
            cstate = "none";
        } else {
            controller = Readiness.truthy(co.get("available")) ? "READY" : ((String) co.get("state")).replace('_', ' ').toUpperCase(Locale.ROOT);
            cstate = worst(a, "controller");
        }
        s.tiles.add(new Tile("CONTROLLER", controller, cstate));
        String setlist = (valid(sl) ? sl.get("cues") + " CUES" : "NONE") + (valid(sl) && !Readiness.truthy(sl.get("confirmed_this_session"))
                && "cache".equals(sl.get("origin")) ? ", FROM CACHE" : "");
        s.tiles.add(new Tile("SETLIST", setlist, valid(sl) ? worst(a, "setlist") : "bad"));
        String imports;
        Map<String, Object> out = imp.get("last_outcome") == null ? null : Readiness.map(imp.get("last_outcome"));
        if (Readiness.truthy(imp.get("in_progress"))) {
            Double ip = dbl(imp.get("progress"));
            imports = "IMPORTING" + (ip != null ? " " + Math.round(ip * 100) + "%" : "");
        } else if (Readiness.truthy(imp.get("pending"))) {
            imports = "PENDING ACTIVATION";
        } else if (out != null && !Readiness.truthy(out.get("ok"))) {
            imports = "LAST IMPORT " + clean(out.get("result"), 20).toUpperCase(Locale.ROOT)
                    + (Readiness.truthy(out.get("previous_setlist_retained")) ? " (old setlist kept)" : "");
        } else {
            imports = "IDLE";
        }
        s.tiles.add(new Tile("IMPORT", imports, worst(a, "import", "storage")));
        if (!live) {                       // a state that is not current says nothing about readiness
            for (int k = 0; k < s.tiles.size(); k++) {
                Tile t = s.tiles.get(k);
                s.tiles.set(k, new Tile(t.title, t.value, "none"));
            }
        }
        s.setlistLines.addAll(Readiness.setlistStatus(p));

        List<Readiness.Issue> shown = new ArrayList<Readiness.Issue>();
        for (Readiness.Issue i : a.issues) {
            if (!"info".equals(i.severity) || live) {
                shown.add(i);
            }
        }
        // blocking first, then warnings, then information, each in the model's order
        for (String sev : new String[] {"blocking", "warning", "info"}) {
            for (Readiness.Issue i : shown) {
                if (i.severity.equals(sev) && live) {
                    if (s.issues.size() < MAX_ISSUES) {
                        s.issues.add(("blocking".equals(sev) ? "FAIL " : "warning".equals(sev) ? "CHECK " : "INFO ") + clean(i.text, 160));
                    } else {
                        s.moreIssues++;
                    }
                }
            }
        }
        s.footer = "cue " + clean(app.get("version"), 16) + "  instance " + clean(((String) app.get("instance")).substring(0, Math.min(8, ((String) app.get("instance")).length())), 8)
                + "  seq " + p.get("seq");
        return s;
    }

    private static boolean valid(Map<String, Object> sl) {
        return Readiness.truthy(sl.get("valid"));
    }
}
