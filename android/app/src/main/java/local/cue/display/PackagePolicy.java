package local.cue.display;

import java.util.ArrayList;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Set;
import java.util.regex.Pattern;

/**
 * Reversible, selective hiding of preinstalled packages. Only packages on an explicit, reviewed allowlist are ever
 * considered; everything else, including everything unknown, is left alone. Hiding uses DevicePolicyManager's
 * setApplicationHidden (no deletion, no data loss) and a journal records exactly what Cue hid so it can be restored.
 */
final class PackagePolicy {
    static final int MAX_BATCH = 10;
    private static final String JOURNAL = "hidden.journal";
    private static final Pattern NAME = Pattern.compile("[A-Za-z][A-Za-z0-9_]*(\\.[A-Za-z][A-Za-z0-9_]*)+");

    /** Packages the device cannot do without, whatever an allowlist says. Role-based protection (launcher, keyboard, ...) is added at run time. */
    private static final String[] PROTECTED_EXACT = {"android", "local.cue.display", "com.android.systemui", "com.android.settings",
            "com.android.packageinstaller", "com.android.shell", "com.android.keychain",
            "com.android.defcontainer", "com.android.certinstaller", "com.android.managedprovisioning", "com.android.phone",
            "com.android.server.telecom", "com.android.location.fused", "com.android.documentsui", "com.android.externalstorage",
            "com.android.mtp", "com.android.nfc", "com.android.vpndialogs", "com.android.sharedstoragebackup",
            "com.android.proxyhandler", "com.android.wallpapercropper", "com.android.backupconfirm"};
    private static final String[] PROTECTED_PREFIX = {"com.android.providers.", "com.android.inputmethod.", "com.android.internal.", "android."};

    private PackagePolicy() {
    }

    static final class Plan {
        final List<String> hide = new ArrayList<String>(), alreadyHidden = new ArrayList<String>(), absent = new ArrayList<String>(),
                refused = new ArrayList<String>(), deferred = new ArrayList<String>();

        String summary() {
            return "hide " + hide + "; already hidden " + alreadyHidden + "; not installed " + absent + "; refused " + refused + "; deferred " + deferred;
        }
    }

    /** One package name per line; '#' starts a comment. Invalid lines are reported in {@code problems}, never silently kept. */
    static List<String> parseAllowlist(String text, List<String> problems) {
        Set<String> seen = new LinkedHashSet<String>();
        int n = 0;
        for (String line : text.split("\n", -1)) {
            n++;
            int hash = line.indexOf('#');
            String name = (hash >= 0 ? line.substring(0, hash) : line).trim();
            if (name.isEmpty()) {
                continue;
            }
            if (NAME.matcher(name).matches()) {
                seen.add(name);
            } else {
                problems.add("line " + n + ": not a package name: " + name);
            }
        }
        return new ArrayList<String>(seen);
    }

    static boolean protectedByName(String pkg) {
        for (String p : PROTECTED_EXACT) {
            if (p.equals(pkg)) {
                return true;
            }
        }
        for (String p : PROTECTED_PREFIX) {
            if (pkg.startsWith(p)) {
                return true;
            }
        }
        return false;
    }

    /** @param roleProtected packages found at run time to be the launcher, keyboard, settings, installer, USB handler, ... */
    static Plan plan(List<String> allowlist, PolicyPort port, Set<String> roleProtected) {
        Plan plan = new Plan();
        Set<String> installed = port.installedPackages();
        for (String pkg : allowlist) {
            if (protectedByName(pkg) || roleProtected.contains(pkg)) {
                plan.refused.add(pkg);
            } else if (!installed.contains(pkg)) {
                plan.absent.add(pkg);
            } else if (port.isHidden(pkg)) {
                plan.alreadyHidden.add(pkg);
            } else if (plan.hide.size() < MAX_BATCH) {
                plan.hide.add(pkg);
            } else {
                plan.deferred.add(pkg);
            }
        }
        return plan;
    }

    /** What Cue has hidden and not yet restored. */
    static List<String> journal(Store store) {
        List<String> out = new ArrayList<String>();
        String raw = store.get(JOURNAL);
        if (raw != null) {
            for (String p : raw.split(",")) {
                if (NAME.matcher(p.trim()).matches()) {
                    out.add(p.trim());
                }
            }
        }
        return out;
    }

    private static void save(Store store, List<String> list) {
        if (list.isEmpty()) {
            store.remove(JOURNAL);
        } else {
            StringBuilder sb = new StringBuilder();
            for (String p : list) {
                sb.append(sb.length() == 0 ? "" : ",").append(p);
            }
            store.put(JOURNAL, sb.toString());
        }
    }

    /** Hides the planned batch. Each name is journalled before it is changed; a failure restores the whole batch. */
    static Provisioning.Result apply(Plan plan, PolicyPort port, Store store) {
        if (!port.isDeviceOwner()) {
            return Provisioning.Result.fail("not device owner: nothing hidden");
        }
        List<String> done = new ArrayList<String>();
        for (String pkg : plan.hide) {
            List<String> j = journal(store);
            if (!j.contains(pkg)) {
                j.add(pkg);
                save(store, j);
            }
            try {
                port.setHidden(pkg, true);
                done.add(pkg);
            } catch (RuntimeException e) {
                done.add(pkg);                       // the failed one too: undo is harmless if it was never hidden
                for (String d : done) {
                    try {
                        port.setHidden(d, false);
                        List<String> left = journal(store);
                        left.remove(d);
                        save(store, left);
                    } catch (RuntimeException again) {
                        // stays in the journal for restoreAll
                    }
                }
                return Provisioning.Result.fail("could not hide " + pkg + " (" + e.getMessage() + "); the batch was restored");
            }
        }
        return Provisioning.Result.ok("hidden " + plan.hide);
    }

    /** Unhides what Cue hid. Packages hidden by someone else before are not in the journal and stay as they were. */
    static Provisioning.Result restoreAll(PolicyPort port, Store store) {
        List<String> failed = new ArrayList<String>();
        List<String> left = new ArrayList<String>();
        Set<String> installed = port.installedPackages();
        for (String pkg : journal(store)) {
            if (!installed.contains(pkg)) {
                continue;                            // uninstalled meanwhile: nothing to restore
            }
            try {
                if (port.isHidden(pkg)) {
                    port.setHidden(pkg, false);
                }
            } catch (RuntimeException e) {
                failed.add(pkg);
                left.add(pkg);
            }
        }
        save(store, left);
        return failed.isEmpty() ? Provisioning.Result.ok("restored") : Provisioning.Result.fail("could not restore " + failed);
    }
}
