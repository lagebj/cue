package local.cue.display;

/** A device policy operation Android refused or could not perform (no ownership, unsupported on this ROM, unknown package). */
final class PolicyException extends RuntimeException {
    PolicyException(String message) {
        super(message);
    }

    PolicyException(String message, Throwable cause) {
        super(message, cause);
    }
}
