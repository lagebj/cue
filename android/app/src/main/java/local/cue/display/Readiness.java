package local.cue.display;

import java.util.ArrayList;
import java.util.HashSet;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.Set;

/**
 * The operator-facing readiness model: a counterpart of cue.presentation.assess() and setlist_status(), producing the
 * same level, headline and issue texts for the same message (checked by the parity test). Pure Java.
 */
final class Readiness {
    static final String READY = "ready", ATTENTION = "attention", NOT_READY = "not_ready";

    static final class Issue {
        final String severity, area, text;

        Issue(String severity, String area, String text) {
            this.severity = severity;
            this.area = area;
            this.text = text;
        }
    }

    static final class Assessment {
        final String level, headline;
        final List<Issue> issues;

        Assessment(String level, String headline, List<Issue> issues) {
            this.level = level;
            this.headline = headline;
            this.issues = issues;
        }
    }

    private Readiness() {
    }

    static String linkHeadline(String link) {
        if (StatusLink.WAITING.equals(link)) {
            return "WAITING FOR CUE";
        }
        if (StatusLink.STALE.equals(link)) {
            return "CONNECTION LOST";
        }
        if (StatusLink.INCOMPATIBLE.equals(link)) {
            return "INCOMPATIBLE STATUS VERSION";
        }
        if (StatusLink.INVALID.equals(link)) {
            return "INVALID STATUS";
        }
        if (StatusLink.SHUTDOWN.equals(link)) {
            return "CUE SHUTTING DOWN";
        }
        return link.toUpperCase(Locale.ROOT);
    }

    static Assessment assess(String link, Map<String, Object> payload, String note) {
        if (!StatusLink.LIVE.equals(link) || payload == null) {
            String head = linkHeadline(link);
            List<Issue> one = new ArrayList<Issue>();
            one.add(new Issue("blocking", "link", head + (note != null && !note.isEmpty() ? ": " + note : "")));
            return new Assessment(NOT_READY, head, one);
        }
        try {
            return assessLive(payload);
        } catch (RuntimeException e) {
            List<Issue> one = new ArrayList<Issue>();
            one.add(new Issue("blocking", "link", "status fields malformed"));
            return new Assessment(NOT_READY, linkHeadline(StatusLink.INVALID), one);
        }
    }

    @SuppressWarnings("unchecked")
    static Map<String, Object> map(Object o) {
        return (Map<String, Object>) o;
    }

    @SuppressWarnings("unchecked")
    static List<Object> list(Object o) {
        return o == null ? new ArrayList<Object>() : (List<Object>) o;
    }

    static boolean truthy(Object v) {
        return Boolean.TRUE.equals(v);
    }

    /** Python's str() for the scalar values the contract carries. */
    static String py(Object v) {
        return v == null ? "None" : v.toString();
    }

    /** Python's `value or fallback` for optional text. */
    static String orElse(Object v, String fallback) {
        return v == null || "".equals(v) ? fallback : py(v);
    }

    private static boolean active(String state) {
        return "starting".equals(state) || "playing".equals(state) || "stopping".equals(state);
    }

    private static Assessment assessLive(Map<String, Object> p) {
        Map<String, Object> pb = map(p.get("playback")), sl = map(p.get("setlist")), imp = map(p.get("import")),
                au = map(p.get("audio")), co = map(p.get("controller")), st = map(p.get("storage"));
        String state = (String) pb.get("state");
        List<Issue> issues = new ArrayList<Issue>();
        if ("initialising".equals(map(p.get("app")).get("lifecycle"))) {
            issues.add(new Issue("blocking", "engine", "Cue is starting up"));
            return new Assessment(NOT_READY, "STARTING UP", issues);
        }
        boolean validSetlist = truthy(sl.get("valid"));
        if ("empty".equals(state) || !validSetlist) {
            add(issues, "blocking", "setlist", "no valid setlist loaded");
        }
        if ("error".equals(state)) {
            add(issues, "blocking", "engine", "playback error: " + orElse(pb.get("error"), "unknown"));
        }
        if ("complete".equals(state)) {
            add(issues, "warning", "engine", "set complete: RESET or PREVIOUS arms a cue");
        }
        if (truthy(au.get("indeterminate"))) {
            add(issues, active(state) ? "warning" : "blocking", "audio", "cannot inspect USB audio interfaces"
                    + (active(state) ? "" : "; GO is refused until they can be read"));
        } else if (truthy(au.get("missing"))) {
            add(issues, "blocking", "audio", "no USB audio interface connected");
        } else if (truthy(au.get("ambiguous"))) {
            add(issues, "blocking", "audio", "several USB audio interfaces connected; GO is refused until one remains");
        } else if ("unknown".equals(au.get("state"))) {
            add(issues, "warning", "audio", "audio output not yet determined");
        } else if (truthy(au.get("null_output"))) {
            add(issues, "warning", "audio", "null output (development): no sound is produced");
        }
        if (truthy(co.get("configured")) && !truthy(co.get("available"))) {
            add(issues, "warning", "controller", "controller " + py(co.get("state")) + ": " + orElse(co.get("detail"), "not available"));
        }
        Map<String, Object> out = imp.get("last_outcome") == null ? null : map(imp.get("last_outcome"));
        if (out != null && !truthy(out.get("ok"))) {
            String kept = truthy(out.get("previous_setlist_retained")) ? "; the previous setlist is still active" : "";
            add(issues, "warning", "import", "last import " + py(out.get("result")) + kept + ": " + orElse(out.get("detail"), "see log"));
        }
        if (truthy(imp.get("pending"))) {
            add(issues, "warning", "import",
                    "a validated setlist is PENDING and not active yet; it activates automatically when playback is idle");
        }
        if (truthy(imp.get("in_progress"))) {
            add(issues, "info", "import", "import in progress (" + py(imp.get("phase"))
                    + "); the current setlist stays in use until a new one is activated");
        }
        List<Object> setlistWarnings = new ArrayList<Object>(list(imp.get("warnings")));
        setlistWarnings.addAll(list(sl.get("warnings")));
        for (Object w : setlistWarnings) {
            add(issues, "warning", "setlist", w);
        }
        for (Object e : list(imp.get("errors"))) {
            add(issues, "warning", "import", e);
        }
        for (Object w : list(st.get("warnings"))) {
            add(issues, "warning", "storage", w);
        }
        if (validSetlist && "cache".equals(sl.get("origin")) && !truthy(sl.get("confirmed_this_session"))) {
            add(issues, "info", "setlist", "cached setlist restored at start; no import has confirmed it this session");
        }
        Set<String> seen = new HashSet<String>();
        List<Issue> unique = new ArrayList<Issue>();
        boolean blocking = false, warning = false;
        for (Issue i : issues) {
            if (seen.add(i.area + "\u0000" + i.text)) {
                unique.add(i);
                blocking |= "blocking".equals(i.severity);
                warning |= "warning".equals(i.severity);
            }
        }
        String level = blocking ? NOT_READY : warning ? ATTENTION : READY;
        String headline;
        if (active(state)) {
            headline = state.toUpperCase(Locale.ROOT);
        } else if ("complete".equals(state)) {
            headline = "SET COMPLETE";
        } else if ("empty".equals(state) || !validSetlist) {
            headline = "NO SETLIST";
        } else if ("error".equals(state)) {
            headline = "ERROR";
        } else {
            headline = READY.equals(level) ? "READY" : ATTENTION.equals(level) ? "READY: CHECK WARNINGS" : "NOT READY";
        }
        return new Assessment(level, headline, unique);
    }

    private static void add(List<Issue> issues, String severity, String area, Object text) {
        if (text != null && !"".equals(text)) {
            issues.add(new Issue(severity, area, py(text)));
        }
    }

    /** One plain line per fact about the setlist and import (cue.presentation.setlist_status). */
    static List<String> setlistStatus(Map<String, Object> p) {
        Map<String, Object> sl = map(p.get("setlist")), imp = map(p.get("import"));
        List<String> lines = new ArrayList<String>();
        if (!truthy(sl.get("valid"))) {
            lines.add("no active setlist");
        } else if (truthy(sl.get("confirmed_this_session"))) {
            lines.add("active setlist confirmed by an import in this run");
        } else if ("cache".equals(sl.get("origin"))) {
            lines.add("active setlist restored from the cache at start; no import has confirmed it in this run");
        } else {
            lines.add("active setlist from the development source (no cache)");
        }
        if (truthy(imp.get("in_progress"))) {
            lines.add("import in progress (" + py(imp.get("phase")) + "); the " + (truthy(sl.get("valid")) ? "current" : "new")
                    + " setlist is not active until activation");
        }
        if (truthy(imp.get("pending"))) {
            lines.add("a validated setlist is PENDING; it is not active yet");
        }
        Map<String, Object> out = imp.get("last_outcome") == null ? null : map(imp.get("last_outcome"));
        if (out != null && !truthy(out.get("ok"))) {
            lines.add("last import " + py(out.get("result")).toUpperCase(Locale.ROOT) + ": "
                    + (truthy(out.get("previous_setlist_retained")) ? "the previous setlist is STILL ACTIVE" : "no setlist is active"));
        }
        return lines;
    }
}
