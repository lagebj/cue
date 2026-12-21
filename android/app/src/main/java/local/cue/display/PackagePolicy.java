package local.cue.display;

import java.util.ArrayList;
import java.util.Collections;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Set;
import java.util.regex.Pattern;

/**
 * Reversible, selective hiding of preinstalled packages. Only packages on an explicit, reviewed allowlist are ever
 * considered; everything else, including everything unknown, is left alone. Hiding uses DevicePolicyManager's
 * setApplicationHidden (no deletion, no data loss) and a journal records exactly what Cue hid so it can be restored.
 *
 * The journal is written (and saved) before each change, an entry is dropped only after the package is verified visible
 * again, and any failure to restore keeps the entry so the same call can simply be repeated.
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

    private static boolean save(Store store, List<String> list) {
        if (list.isEmpty()) {
            return Kv.remove(store, JOURNAL);
        }
        StringBuilder sb = new StringBuilder();
        for (String p : list) {
            sb.append(sb.length() == 0 ? "" : ",").append(p);
        }
        return Kv.put(store, JOURNAL, sb.toString());
    }

    private static boolean journalAdd(Store store, String pkg) {
        List<String> j = journal(store);
        if (j.contains(pkg)) {
            return true;
        }
        j.add(pkg);
        return save(store, j);
    }

    /** Hides the planned batch. Each name is journalled (and the journal saved) before it is changed; a failure undoes the whole batch. */
    static Provisioning.Result apply(Plan plan, PolicyPort port, Store store) {
        if (!port.isDeviceOwner()) {
            return Provisioning.Result.fail("not device owner: nothing hidden");
        }
        List<String> touched = new ArrayList<String>();
        for (String pkg : plan.hide) {
            if (!journalAdd(store, pkg)) {
                return rollback(touched, port, store, "could not record " + pkg + " in the recovery journal, so it was not hidden");
            }
            touched.add(pkg);
            try {
                port.setHidden(pkg, true);
                if (!port.isHidden(pkg)) {
                    throw new PolicyException("Android did not hide " + pkg);
                }
            } catch (RuntimeException e) {
                return rollback(touched, port, store, "could not hide " + pkg + " (" + e.getMessage() + ")");
            }
        }
        return Provisioning.Result.ok("hidden " + plan.hide);
    }

    /** Undoes a failed batch and reports exactly what is still hidden. */
    private static Provisioning.Result rollback(List<String> touched, PolicyPort port, Store store, String why) {
        List<String> outstanding = new ArrayList<String>();
        List<String> journal = journal(store);
        for (String pkg : touched) {
            try {
                if (port.isHidden(pkg)) {
                    port.setHidden(pkg, false);
                }
                if (port.isHidden(pkg)) {
                    outstanding.add(pkg);
                } else {
                    journal.remove(pkg);
                }
            } catch (RuntimeException e) {
                outstanding.add(pkg);
            }
        }
        save(store, journal);                              // an entry that stays is harmless: restoreAll drops it when the package is visible
        if (outstanding.isEmpty()) {
            return Provisioning.Result.fail(why + "; the batch was restored and verified");
        }
        return Provisioning.Result.partial(why + "; STILL HIDDEN: " + outstanding + " (kept in the journal, use Restore to retry)", outstanding);
    }

    /** Unhides what Cue hid. Packages hidden by someone else before are not in the journal and stay as they were. Safe to repeat. */
    static Provisioning.Result restoreAll(PolicyPort port, Store store) {
        List<String> outstanding = new ArrayList<String>();
        List<String> restored = new ArrayList<String>();
        Set<String> installed = port.installedPackages();
        for (String pkg : journal(store)) {
            if (!installed.contains(pkg)) {
                continue;                            // uninstalled meanwhile: nothing to restore
            }
            try {
                if (port.isHidden(pkg)) {
                    port.setHidden(pkg, false);
                }
                if (port.isHidden(pkg)) {
                    outstanding.add(pkg);
                } else {
                    restored.add(pkg);
                }
            } catch (RuntimeException e) {
                outstanding.add(pkg);
            }
        }
        String why = (restored.isEmpty() ? "" : "restored " + restored + "; ") + (outstanding.isEmpty() ? "" : "STILL HIDDEN or unverified " + outstanding + "; ");
        if (!save(store, outstanding)) {
            // The journal still holds every entry (a failed write changes nothing), so a repeat is safe and complete.
            String journalFailure = "the recovery journal could not be updated and still lists every entry, repeating Restore is safe";
            if (outstanding.isEmpty()) {
                return Provisioning.Result.fail(why + journalFailure);
            }
            return Provisioning.Result.partial(why + journalFailure, outstanding);
        }
        if (outstanding.isEmpty()) {
            return Provisioning.Result.ok("restored " + restored);
        }
        return Provisioning.Result.partial(why + "kept in the journal, repeat Restore", outstanding);
    }

    /**
     * Recovery for a missing or lost journal (for example after the app data was cleared): unhide every allowlisted package
     * that is currently hidden, whether or not it was journalled. Explicit and separate because it also unhides a listed
     * package that someone else had hidden before.
     */
    static Provisioning.Result restoreListed(List<String> allowlist, PolicyPort port, Store store) {
        List<String> outstanding = new ArrayList<String>();
        Set<String> installed = port.installedPackages();
        for (String pkg : allowlist) {
            if (!installed.contains(pkg) || protectedByName(pkg)) {
                continue;
            }
            try {
                if (port.isHidden(pkg)) {
                    port.setHidden(pkg, false);
                }
                if (port.isHidden(pkg)) {
                    outstanding.add(pkg);
                }
            } catch (RuntimeException e) {
                outstanding.add(pkg);
            }
        }
        Provisioning.Result journalPass = restoreAll(port, store);
        if (!outstanding.isEmpty()) {
            return Provisioning.Result.partial("could not restore " + outstanding, outstanding);
        }
        return journalPass.ok ? Provisioning.Result.ok("every listed package is visible") : journalPass;
    }

    static List<String> none() {
        return Collections.emptyList();
    }
}
