package local.cue.display;

import java.util.ArrayList;
import java.util.Collections;
import java.util.List;

/**
 * The reversible sequences of dedicated-device operation: enabling it, disabling it, repairing a half-applied state and
 * giving up device ownership. The persisted "dedicated" flag is set last when enabling and cleared first when disabling,
 * so an interruption at any point leaves either the ordinary display or a fully consistent dedicated one, never a
 * lock the operator cannot leave. Ownership is relinquished only after every other policy has been restored.
 *
 * Every report is truthful: a policy call that returned normally is verified by asking Android again, a rollback that did
 * not complete is a PARTIAL result naming what is outstanding, and nothing is called "removed" or "unmanaged" unless it is.
 */
final class Provisioning {
    private static final String FLAG = "dedicated.enabled", RECONCILE = "reconcile.last";

    private Provisioning() {
    }

    static final class Result {
        final boolean ok;
        /** Some, but not all, of an operation took effect; {@link #outstanding} names what did not. Never true together with {@link #ok}. */
        final boolean partial;
        final String reason;
        final List<String> outstanding;

        private Result(boolean ok, boolean partial, String reason, List<String> outstanding) {
            this.ok = ok;
            this.partial = partial;
            this.reason = reason;
            this.outstanding = outstanding;
        }

        static Result ok(String what) {
            return new Result(true, false, what, Collections.<String>emptyList());
        }

        static Result fail(String why) {
            return new Result(false, false, why, Collections.<String>emptyList());
        }

        static Result partial(String why, List<String> outstanding) {
            return new Result(false, true, why, outstanding);
        }
    }

    static boolean enabled(Store store) {
        return "1".equals(store.get(FLAG));
    }

    /** The outcome of the last reconcile ("ok" or the reason it failed); null when none was recorded. */
    static String lastReconcile(Store store) {
        return store.get(RECONCILE);
    }

    static Result enable(PolicyPort port, Maintenance m, Store store, long now) {
        if (!port.isDeviceOwner()) {
            return Result.fail("this app is not the device owner");
        }
        if (!m.configured()) {
            return Result.fail("no maintenance credential is configured");
        }
        if (!m.escapeTested()) {
            return Result.fail("the maintenance escape has not been tested yet (authorise once with the PIN)");
        }
        if (!m.active(now)) {
            return Result.fail("maintenance authorisation required");
        }
        String problem = null;
        try {
            port.setLockTaskAuthorized(true);
            if (!port.isLockTaskPermitted()) {
                throw new PolicyException("Android does not permit lock-task for this package");
            }
            port.setPersistentHome(true);
            if (!port.isPersistentHome()) {
                throw new PolicyException("the HOME component did not become enabled");
            }
        } catch (RuntimeException e) {
            problem = "policy failure: " + e.getMessage();
        }
        // The flag and the outcome of the policy check are saved together, so a repaired configuration can never be left
        // beside the stale failure of an earlier reconcile, nor the other way round.
        if (problem == null && !Kv.write(store, Kv.map(FLAG, "1", RECONCILE, "ok"), Collections.<String>emptyList())) {
            problem = "dedicated mode not saved (storage write failed)";
        }
        if (problem == null) {
            return Result.ok("dedicated mode enabled");
        }
        Kv.put(store, RECONCILE, "enable failed: " + problem);      // actionable failure information; best effort, the failure is reported anyway
        Result undone = undoReport(port);
        if (undone.ok) {
            return Result.fail(problem + "; rolled back and verified");
        }
        return Result.partial(problem + "; ROLLBACK INCOMPLETE, outstanding: " + undone.outstanding + " (the next start repairs it, the flag was never set)", undone.outstanding);
    }

    static Result disable(PolicyPort port, Store store) {
        if (!Kv.remove(store, FLAG)) {
            return Result.fail("dedicated mode is still enabled: the change could not be saved, nothing else was touched");
        }
        return undoReport(port);
    }

    /** Repairs what an interruption left behind; never throws and never locks anything. */
    static Result reconcile(PolicyPort port, Store store) {
        Result r;
        try {
            if (!port.isDeviceOwner()) {
                r = Result.ok("not device owner: ordinary display");
            } else if (!enabled(store)) {
                if (port.isLockTaskPermitted() || port.isPersistentHome()) {
                    Result undone = undoReport(port);
                    r = undone.ok ? Result.ok("removed leftovers of an interrupted enable") : undone;
                } else {
                    r = Result.ok("nothing to do");
                }
            } else {
                if (!port.isLockTaskPermitted()) {
                    port.setLockTaskAuthorized(true);
                }
                port.setPersistentHome(true);        // always: Android forgets the persistent HOME registration when the APK is replaced
                r = port.isLockTaskPermitted() ? Result.ok("dedicated configuration complete")
                        : Result.fail("lock-task is not permitted after re-applying the policy");
            }
        } catch (RuntimeException e) {
            r = Result.fail("reconcile: " + e.getMessage());     // the app then runs as the ordinary display (Mode.DEGRADED)
        }
        String outcome = r.ok ? "ok" : r.reason;
        if (!outcome.equals(store.get(RECONCILE)) && !Kv.put(store, RECONCILE, outcome)) {
            return Result.fail("reconcile " + (r.ok ? "succeeded" : "failed (" + r.reason + ")") + " but its outcome could not be saved"
                    + (r.ok ? ", so the previous outcome still stands until the next successful save" : ""));
        }
        return r;
    }

    /** Full return to an unmanaged device: policies first, ownership last, and only if everything before it worked. */
    static Result deprovision(PolicyPort port, Store store) {
        if (!Kv.remove(store, FLAG)) {
            return Result.fail("nothing was changed: the dedicated flag could not be cleared, ownership kept");
        }
        try {
            port.leaveLockTask();
        } catch (RuntimeException e) {
            return Result.fail("could not leave lock task: " + e.getMessage() + "; ownership kept so this can be retried");
        }
        Result restored = PackagePolicy.restoreAll(port, store);
        if (!restored.ok) {
            return restored.partial ? Result.partial(restored.reason + "; ownership kept so this can be retried", restored.outstanding)
                    : Result.fail(restored.reason + "; ownership kept so this can be retried");
        }
        Result cleared = undoReport(port);
        if (!cleared.ok) {
            return Result.partial(cleared.reason + "; ownership kept so this can be retried", cleared.outstanding);
        }
        try {
            port.relinquishOwner();
        } catch (RuntimeException e) {
            return Result.fail("policies are restored but ownership could not be relinquished: " + e.getMessage());
        }
        if (port.isDeviceOwner()) {
            return Result.fail("policies are restored, but this app is still the device owner (ownership was not removed)");
        }
        return Result.ok("device owner removed; the device is unmanaged");
    }

    /** Removes the dedicated policies and verifies each one afterwards. */
    private static Result undoReport(PolicyPort port) {
        List<String> outstanding = new ArrayList<String>();
        StringBuilder problems = new StringBuilder();
        try {
            port.leaveLockTask();
        } catch (RuntimeException e) {
            problems.append("leave lock-task: ").append(e.getMessage()).append("; ");
            outstanding.add("lock-task session");
        }
        if (outstanding.isEmpty() && port.isInLockTask()) {
            problems.append("lock-task did not end; ");
            outstanding.add("lock-task session");
        }
        try {
            port.setPersistentHome(false);
            if (port.isPersistentHome()) {
                throw new PolicyException("the HOME component is still enabled");
            }
        } catch (RuntimeException e) {
            problems.append("persistent HOME: ").append(e.getMessage()).append("; ");
            outstanding.add("persistent HOME");
        }
        try {
            port.setLockTaskAuthorized(false);
            if (port.isLockTaskPermitted()) {
                throw new PolicyException("Android still permits lock-task");
            }
        } catch (RuntimeException e) {
            problems.append("lock-task list still permits this package (").append(e.getMessage()).append("); ");
            outstanding.add("lock-task permission");
        }
        return outstanding.isEmpty() ? Result.ok("policies removed and verified")
                : Result.partial("not everything was removed: " + problems, outstanding);
    }
}
