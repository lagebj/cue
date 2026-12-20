package local.cue.display;

/**
 * The reversible sequences of dedicated-device operation: enabling it, disabling it, repairing a half-applied state and
 * giving up device ownership. The persisted "dedicated" flag is set last when enabling and cleared first when disabling,
 * so an interruption at any point leaves either the ordinary display or a fully consistent dedicated one, never a
 * lock the operator cannot leave. Ownership is relinquished only after every other policy has been restored.
 */
final class Provisioning {
    private static final String FLAG = "dedicated.enabled";

    private Provisioning() {
    }

    static final class Result {
        final boolean ok;
        final String reason;

        private Result(boolean ok, String reason) {
            this.ok = ok;
            this.reason = reason;
        }

        static Result ok(String what) {
            return new Result(true, what);
        }

        static Result fail(String why) {
            return new Result(false, why);
        }
    }

    static boolean enabled(Store store) {
        return "1".equals(store.get(FLAG));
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
        try {
            port.setLockTaskAuthorized(true);
            if (!port.isLockTaskPermitted()) {
                throw new PolicyException("Android does not permit lock-task for this package");
            }
            port.setPersistentHome(true);
        } catch (RuntimeException e) {
            undo(port);
            return Result.fail("policy failure: " + e.getMessage() + " (rolled back)");
        }
        store.put(FLAG, "1");
        return Result.ok("dedicated mode enabled");
    }

    static Result disable(PolicyPort port, Store store) {
        store.remove(FLAG);                            // first: nothing may lock the screen again from here on
        return undoReport(port);
    }

    /** Repairs what an interruption left behind; never throws and never locks anything. */
    static Result reconcile(PolicyPort port, Store store) {
        try {
            if (!port.isDeviceOwner()) {
                return Result.ok("not device owner: ordinary display");
            }
            if (!enabled(store)) {
                if (port.isLockTaskPermitted() || port.isPersistentHome()) {
                    undo(port);
                    return Result.ok("removed leftovers of an interrupted enable");
                }
                return Result.ok("nothing to do");
            }
            if (!port.isLockTaskPermitted()) {
                port.setLockTaskAuthorized(true);
            }
            port.setPersistentHome(true);        // always: Android forgets the persistent HOME registration when the APK is replaced
            return Result.ok("dedicated configuration complete");
        } catch (RuntimeException e) {
            return Result.fail("reconcile: " + e.getMessage());     // the app then runs as the ordinary display (Mode.DEGRADED)
        }
    }

    /** Full return to an unmanaged device: policies first, ownership last, and only if everything before it worked. */
    static Result deprovision(PolicyPort port, Store store) {
        store.remove(FLAG);
        try {
            port.leaveLockTask();
        } catch (RuntimeException e) {
            return Result.fail("could not leave lock task: " + e.getMessage());
        }
        Result restored = PackagePolicy.restoreAll(port, store);
        if (!restored.ok) {
            return Result.fail(restored.reason + "; ownership kept so this can be retried");
        }
        Result cleared = undoReport(port);
        if (!cleared.ok) {
            return Result.fail(cleared.reason + "; ownership kept so this can be retried");
        }
        try {
            port.relinquishOwner();
        } catch (RuntimeException e) {
            return Result.fail("policies are restored but ownership could not be relinquished: " + e.getMessage());
        }
        return Result.ok("device owner removed; the device is unmanaged");
    }

    private static void undo(PolicyPort port) {
        undoReport(port);
    }

    private static Result undoReport(PolicyPort port) {
        StringBuilder problems = new StringBuilder();
        try {
            port.leaveLockTask();
        } catch (RuntimeException e) {
            problems.append("leave lock task: ").append(e.getMessage()).append("; ");
        }
        try {
            port.setPersistentHome(false);
        } catch (RuntimeException e) {
            problems.append("home: ").append(e.getMessage()).append("; ");
        }
        try {
            port.setLockTaskAuthorized(false);
        } catch (RuntimeException e) {
            problems.append("lock-task list: ").append(e.getMessage()).append("; ");
        }
        return problems.length() == 0 ? Result.ok("policies removed") : Result.fail(problems.toString());
    }
}
