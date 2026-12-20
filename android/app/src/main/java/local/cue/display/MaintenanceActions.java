package local.cue.display;

import java.util.List;
import java.util.Set;

/**
 * The one place where privileged maintenance operations run. Each call re-checks that the maintenance session is live at
 * the moment it executes, so a screen, button or confirmation dialog that was built while the session was valid cannot
 * act after it expired, ended or belonged to another boot. The activity holds no policy logic of its own.
 */
final class MaintenanceActions {
    interface Clock {
        long now();
    }

    private final PolicyPort port;
    private final Store store;
    private final Maintenance maintenance;
    private final Clock clock;

    MaintenanceActions(PolicyPort port, Store store, Maintenance maintenance, Clock clock) {
        this.port = port;
        this.store = store;
        this.maintenance = maintenance;
        this.clock = clock;
    }

    /** Ok only while the session is live right now. */
    Provisioning.Result gate() {
        return maintenance.active(clock.now()) ? Provisioning.Result.ok("authorised")
                : Provisioning.Result.fail("maintenance session expired or ended: authorise again with the PIN");
    }

    /** Before opening Android Settings or Developer options (Android itself cannot be gated once they are open). */
    Provisioning.Result mayOpenExternal() {
        return gate();
    }

    Provisioning.Result enableDedicated() {
        Provisioning.Result g = gate();
        return g.ok ? Provisioning.enable(port, maintenance, store, clock.now()) : g;
    }

    Provisioning.Result disableDedicated() {
        Provisioning.Result g = gate();
        return g.ok ? Provisioning.disable(port, store) : g;
    }

    /** Read-only: builds what a confirmation dialog shows. Applying it is {@link #hide}. */
    PackagePolicy.Plan planHiding(List<String> allowlist, Set<String> roleProtected) {
        return PackagePolicy.plan(allowlist, port, roleProtected);
    }

    Provisioning.Result hide(PackagePolicy.Plan plan) {
        Provisioning.Result g = gate();
        return g.ok ? PackagePolicy.apply(plan, port, store) : g;
    }

    Provisioning.Result restore() {
        Provisioning.Result g = gate();
        return g.ok ? PackagePolicy.restoreAll(port, store) : g;
    }

    Provisioning.Result restoreListed(List<String> allowlist) {
        Provisioning.Result g = gate();
        return g.ok ? PackagePolicy.restoreListed(allowlist, port, store) : g;
    }

    Provisioning.Result changePin(String pin) {
        Provisioning.Result g = gate();
        if (!g.ok) {
            return g;
        }
        Maintenance.PinResult r = maintenance.setPin(pin, clock.now());
        switch (r) {
            case OK:
                return Provisioning.Result.ok("PIN changed");
            case TOO_SHORT:
                return Provisioning.Result.fail("PIN too short");
            case NOT_DIGITS:
                return Provisioning.Result.fail("PIN must be digits only");
            case STORAGE_ERROR:
                return Provisioning.Result.fail("PIN not changed: it could not be saved");
            default:
                return Provisioning.Result.fail("not authorised");
        }
    }

    Provisioning.Result deprovision() {
        Provisioning.Result g = gate();
        return g.ok ? Provisioning.deprovision(port, store) : g;
    }

    /** Ends the session on request. Always stops this instance from acting; says so when the end could not be saved. */
    Provisioning.Result endSession() {
        return maintenance.end() ? Provisioning.Result.ok("maintenance ended")
                : Provisioning.Result.fail("the end could not be saved; the session will expire by itself at the latest in " + (Maintenance.SESSION_MS / 60000) + " min");
    }
}
