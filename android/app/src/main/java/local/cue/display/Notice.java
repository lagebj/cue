package local.cue.display;

import java.util.Map;

/** A NOTICE frame: the host adapter's statement of why it is sending no status (waiting, stale, invalid, incompatible). */
final class Notice {
    final String link, detail;

    private Notice(String link, String detail) {
        this.link = link;
        this.detail = detail;
    }

    static Notice of(String link, String detail) {
        return new Notice(link, detail);
    }

    /** null when the payload is not a well-formed notice (it is then ignored, never trusted). */
    static Notice parse(byte[] payload) {
        try {
            Object o = Json.parse(payload);
            if (!(o instanceof Map)) {
                return null;
            }
            Map<?, ?> m = (Map<?, ?>) o;
            Object link = m.get("link"), detail = m.get("detail");
            if (!(link instanceof String) || !(detail instanceof String) || ((String) detail).length() > 200) {
                return null;
            }
            String l = (String) link;
            if (!(l.equals(StatusLink.WAITING) || l.equals(StatusLink.STALE) || l.equals(StatusLink.INVALID) || l.equals(StatusLink.INCOMPATIBLE))) {
                return null;
            }
            return new Notice(l, (String) detail);
        } catch (Json.JsonException e) {
            return null;
        }
    }
}
