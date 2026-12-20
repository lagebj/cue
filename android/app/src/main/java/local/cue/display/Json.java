package local.cue.display;

import java.math.BigInteger;
import java.nio.ByteBuffer;
import java.nio.charset.CharacterCodingException;
import java.nio.charset.CodingErrorAction;
import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;

/**
 * A small strict JSON reader with the same acceptance rules as the Python reference's json.loads (RFC 8259 syntax;
 * NaN and Infinity are rejected). Integers are BigInteger (any size, never an exception), numbers with a fraction or
 * exponent are Double, objects are LinkedHashMap (the last duplicate key wins, as in Python), arrays are List.
 * Pure Java (no Android classes) so it is unit-tested on the JVM.
 */
final class Json {
    /** kind is the name of the Python exception the reference reports, so the operator-facing note is identical. */
    static final class JsonException extends Exception {
        final String kind;

        JsonException(String kind) {
            super(kind);
            this.kind = kind;
        }
    }

    private static final int MAX_DEPTH = 200;
    private final String s;
    private int i;

    private Json(String s) {
        this.s = s;
    }

    static Object parse(byte[] raw) throws JsonException {
        String text;
        try {
            text = java.nio.charset.StandardCharsets.UTF_8.newDecoder()
                    .onMalformedInput(CodingErrorAction.REPORT).onUnmappableCharacter(CodingErrorAction.REPORT)
                    .decode(ByteBuffer.wrap(raw)).toString();
        } catch (CharacterCodingException e) {
            throw new JsonException("UnicodeDecodeError");
        }
        Json p = new Json(text);
        p.ws();
        Object v = p.value(0);
        p.ws();
        if (p.i != p.s.length()) {
            throw new JsonException("JSONDecodeError");
        }
        return v;
    }

    private void ws() {
        while (i < s.length()) {
            char c = s.charAt(i);
            if (c == ' ' || c == '\t' || c == '\n' || c == '\r') {
                i++;
            } else {
                break;
            }
        }
    }

    private JsonException bad() {
        return new JsonException("JSONDecodeError");
    }

    private Object value(int depth) throws JsonException {
        if (depth > MAX_DEPTH) {
            throw new JsonException("RecursionError");
        }
        if (i >= s.length()) {
            throw bad();
        }
        char c = s.charAt(i);
        switch (c) {
            case '{':
                return object(depth);
            case '[':
                return array(depth);
            case '"':
                return string();
            case 't':
                return literal("true", Boolean.TRUE);
            case 'f':
                return literal("false", Boolean.FALSE);
            case 'n':
                return literal("null", null);
            case 'N':
                if (s.startsWith("NaN", i)) {
                    throw new JsonException("ValueError");
                }
                throw bad();
            case 'I':
                if (s.startsWith("Infinity", i)) {
                    throw new JsonException("ValueError");
                }
                throw bad();
            default:
                if (c == '-' && s.startsWith("-Infinity", i)) {
                    throw new JsonException("ValueError");
                }
                if (c == '-' || (c >= '0' && c <= '9')) {
                    return number();
                }
                throw bad();
        }
    }

    private Object literal(String word, Object value) throws JsonException {
        if (!s.startsWith(word, i)) {
            throw bad();
        }
        i += word.length();
        return value;
    }

    private Object number() throws JsonException {
        int start = i;
        if (s.charAt(i) == '-') {
            i++;
        }
        if (i >= s.length()) {
            throw bad();
        }
        if (s.charAt(i) == '0') {
            i++;
        } else if (s.charAt(i) >= '1' && s.charAt(i) <= '9') {
            while (i < s.length() && isDigit(s.charAt(i))) {
                i++;
            }
        } else {
            throw bad();
        }
        boolean real = false;
        if (i + 1 < s.length() && s.charAt(i) == '.' && isDigit(s.charAt(i + 1))) {
            real = true;
            i++;
            while (i < s.length() && isDigit(s.charAt(i))) {
                i++;
            }
        }
        if (i < s.length() && (s.charAt(i) == 'e' || s.charAt(i) == 'E')) {
            int j = i + 1;
            if (j < s.length() && (s.charAt(j) == '+' || s.charAt(j) == '-')) {
                j++;
            }
            if (j < s.length() && isDigit(s.charAt(j))) {
                while (j < s.length() && isDigit(s.charAt(j))) {
                    j++;
                }
                real = true;
                i = j;
            }
        }
        String t = s.substring(start, i);
        return real ? (Object) Double.valueOf(Double.parseDouble(t)) : (Object) new BigInteger(t);
    }

    private static int hex(char c) {
        if (c >= '0' && c <= '9') {
            return c - '0';
        }
        if (c >= 'a' && c <= 'f') {
            return c - 'a' + 10;
        }
        if (c >= 'A' && c <= 'F') {
            return c - 'A' + 10;
        }
        return -1;
    }

    private static boolean isDigit(char c) {
        return c >= '0' && c <= '9';
    }

    private String string() throws JsonException {
        i++;
        StringBuilder b = new StringBuilder();
        while (true) {
            if (i >= s.length()) {
                throw bad();
            }
            char c = s.charAt(i++);
            if (c == '"') {
                return b.toString();
            }
            if (c < 0x20) {
                throw bad();
            }
            if (c != '\\') {
                b.append(c);
                continue;
            }
            if (i >= s.length()) {
                throw bad();
            }
            char e = s.charAt(i++);
            switch (e) {
                case '"': b.append('"'); break;
                case '\\': b.append('\\'); break;
                case '/': b.append('/'); break;
                case 'b': b.append('\b'); break;
                case 'f': b.append('\f'); break;
                case 'n': b.append('\n'); break;
                case 'r': b.append('\r'); break;
                case 't': b.append('\t'); break;
                case 'u':
                    if (i + 4 > s.length()) {
                        throw bad();
                    }
                    int code = 0;
                    for (int k = 0; k < 4; k++) {
                        int d = hex(s.charAt(i + k));
                        if (d < 0) {
                            throw bad();
                        }
                        code = code * 16 + d;
                    }
                    i += 4;
                    b.append((char) code);
                    break;
                default:
                    throw bad();
            }
        }
    }

    private List<Object> array(int depth) throws JsonException {
        i++;
        List<Object> out = new ArrayList<Object>();
        ws();
        if (i < s.length() && s.charAt(i) == ']') {
            i++;
            return out;
        }
        while (true) {
            ws();
            out.add(value(depth + 1));
            ws();
            if (i >= s.length()) {
                throw bad();
            }
            char c = s.charAt(i++);
            if (c == ']') {
                return out;
            }
            if (c != ',') {
                throw bad();
            }
        }
    }

    private Map<String, Object> object(int depth) throws JsonException {
        i++;
        Map<String, Object> out = new LinkedHashMap<String, Object>();
        ws();
        if (i < s.length() && s.charAt(i) == '}') {
            i++;
            return out;
        }
        while (true) {
            ws();
            if (i >= s.length() || s.charAt(i) != '"') {
                throw bad();
            }
            String key = string();
            ws();
            if (i >= s.length() || s.charAt(i++) != ':') {
                throw bad();
            }
            ws();
            out.put(key, value(depth + 1));
            ws();
            if (i >= s.length()) {
                throw bad();
            }
            char c = s.charAt(i++);
            if (c == '}') {
                return out;
            }
            if (c != ',') {
                throw bad();
            }
        }
    }

    // -- serialising (used by the tests to build messages) -----------------------------------------
    static String write(Object v) {
        StringBuilder b = new StringBuilder();
        write(b, v);
        return b.toString();
    }

    @SuppressWarnings("unchecked")
    private static void write(StringBuilder b, Object v) {
        if (v == null) {
            b.append("null");
        } else if (v instanceof Boolean || v instanceof BigInteger) {
            b.append(v);
        } else if (v instanceof Double) {
            b.append(v);
        } else if (v instanceof String) {
            b.append('"');
            String t = (String) v;
            for (int k = 0; k < t.length(); k++) {
                char c = t.charAt(k);
                if (c == '"' || c == '\\') {
                    b.append('\\').append(c);
                } else if (c < 0x20 || c > 0x7e) {
                    b.append(String.format("\\u%04x", (int) c));
                } else {
                    b.append(c);
                }
            }
            b.append('"');
        } else if (v instanceof List) {
            b.append('[');
            boolean first = true;
            for (Object o : (List<Object>) v) {
                if (!first) {
                    b.append(',');
                }
                first = false;
                write(b, o);
            }
            b.append(']');
        } else {
            b.append('{');
            boolean first = true;
            for (Map.Entry<String, Object> e : ((Map<String, Object>) v).entrySet()) {
                if (!first) {
                    b.append(',');
                }
                first = false;
                write(b, e.getKey());
                b.append(':');
                write(b, e.getValue());
            }
            b.append('}');
        }
    }
}
