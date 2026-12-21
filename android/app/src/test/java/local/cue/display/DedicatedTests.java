package local.cue.display;

import java.util.ArrayList;
import java.util.Arrays;
import java.util.HashMap;
import java.util.HashSet;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Map;
import java.util.Set;

import static local.cue.display.TestMain.eq;
import static local.cue.display.TestMain.test;
import static local.cue.display.TestMain.yes;

/**
 * Plain-JVM tests of the dedicated-device decisions: when the screen is locked to Cue, who may leave it, which packages may
 * be hidden and how everything is undone. None of this is evidence about the ZenPad: a fake policy port stands in for
 * Android's DevicePolicyManager. Physical results are recorded separately in docs/ACCEPTANCE.md.
 */
final class DedicatedTests {
    private DedicatedTests() {
    }

    /** A store that can fail: every write, the Nth write, or tear a write (apply only its first entries, then report failure). */
    static final class MemStore implements Store {
        final Map<String, String> map = new HashMap<String, String>();
        boolean failWrites;
        int failAtWrite = -1, tornAfter = -1, writes;

        public String get(String k) {
            return map.get(k);
        }

        public boolean write(Map<String, String> puts, java.util.Collection<String> removes) {
            int index = writes++;
            if (failWrites || index == failAtWrite) {
                return false;
            }
            int allowed = tornAfter >= 0 ? tornAfter : Integer.MAX_VALUE;
            for (Map.Entry<String, String> e : puts.entrySet()) {
                if (allowed-- <= 0) {
                    return false;
                }
                map.put(e.getKey(), e.getValue());
            }
            for (String k : removes) {
                if (allowed-- <= 0) {
                    return false;
                }
                map.remove(k);
            }
            return tornAfter < 0;
        }

        /** Test setup only: a direct write that cannot fail and is not counted. */
        void put(String k, String v) {
            map.put(k, v);
        }

        void remove(String k) {
            map.remove(k);
        }
    }

    /** A DevicePolicyManager stand-in with injectable failures. Records the order of calls. */
    static class FakePort implements PolicyPort {
        boolean owner = true, lockTaskAuthorized, persistentHome, inLockTask, ownerCleared;
        boolean refuseLockTaskAuthorisation, failHome, failHomeOff, failRelinquish;
        boolean stickyLock, ignoreLockTaskRemoval, stickyHidden, silentOwnerKeep;
        final Set<String> installed = new LinkedHashSet<String>();
        final Set<String> hidden = new HashSet<String>();
        final Set<String> failHide = new HashSet<String>(), failUnhide = new HashSet<String>();
        final List<String> calls = new ArrayList<String>();

        public boolean isDeviceOwner() {
            return owner;
        }

        public boolean isLockTaskPermitted() {
            return lockTaskAuthorized && !refuseLockTaskAuthorisation;
        }

        public void setLockTaskAuthorized(boolean on) {
            calls.add("lockTask=" + on);
            if (!on && ignoreLockTaskRemoval) {
                return;                                  // Android returned normally but did not change anything
            }
            lockTaskAuthorized = on;
        }

        public boolean isPersistentHome() {
            return persistentHome;
        }

        public void setPersistentHome(boolean on) {
            calls.add("home=" + on);
            if ((failHome && on) || (failHomeOff && !on)) {
                throw new PolicyException("home refused");
            }
            persistentHome = on;
        }

        public boolean isHidden(String pkg) {
            return hidden.contains(pkg);
        }

        public void setHidden(String pkg, boolean h) {
            calls.add((h ? "hide " : "unhide ") + pkg);
            if (h ? failHide.contains(pkg) : failUnhide.contains(pkg)) {
                throw new PolicyException("refused " + pkg);
            }
            if (h) {
                hidden.add(pkg);
            } else if (!stickyHidden) {
                hidden.remove(pkg);
            }
        }

        public Set<String> installedPackages() {
            return installed;
        }

        public boolean isInLockTask() {
            return inLockTask;
        }

        public void leaveLockTask() {
            calls.add("leaveLockTask");
            if (!stickyLock) {
                inLockTask = false;
            }
        }

        public void relinquishOwner() {
            calls.add("relinquish");
            if (failRelinquish) {
                throw new PolicyException("refused");
            }
            if (silentOwnerKeep) {
                return;                                  // returned normally, ownership still there
            }
            owner = false;
            ownerCleared = true;
        }
    }

    static Maintenance maintenanceWithPin(MemStore st, String pin) {
        Maintenance m = new Maintenance(st, "boot-1", 10);   // few iterations: speed, not security, in tests
        yes(m.setPin(pin, 0) == Maintenance.PinResult.OK, "pin set");
        return m;
    }

    static FakePort readyPort(MemStore st, Maintenance m) {
        FakePort p = new FakePort();
        yes(m.authorize("123456", 1000) == Maintenance.Outcome.OK, "escape tested");
        return p;
    }

    static Dedicated.State state(boolean owner, boolean enabled, boolean permitted, boolean inLock, boolean maint) {
        return new Dedicated.State(owner, enabled, permitted, inLock, maint, true, true);
    }

    static void run() {
        modeTests();
        maintenanceTests();
        provisioningTests();
        packageTests();
        restartTests();
        tapTests();
        RemediationTests.run();
    }

    // -- when the screen is locked to Cue ------------------------------------------------------------------------------
    static void modeTests() {
        test("dedicated: an unmanaged device is an ordinary display and is never locked", new TestMain.Body() {
            public void run() {
                eq(Dedicated.Mode.UNMANAGED, Dedicated.mode(state(false, false, false, false, false)), "mode");
                eq(Dedicated.Action.NONE, Dedicated.onVisible(state(false, false, false, false, false)), "no action");
            }
        });
        test("dedicated: device owner alone does not lock; dedicated mode needs deliberate activation", new TestMain.Body() {
            public void run() {
                eq(Dedicated.Mode.MANAGED, Dedicated.mode(state(true, false, true, false, false)), "mode");
                eq(Dedicated.Action.NONE, Dedicated.onVisible(state(true, false, true, false, false)), "not locked");
            }
        });
        test("dedicated: enabled with owner and authorised package enters lock task, once", new TestMain.Body() {
            public void run() {
                eq(Dedicated.Mode.REQUESTED, Dedicated.mode(state(true, true, true, false, false)), "enabled but not yet locked is only requested");
                eq(Dedicated.Mode.OPERATIONAL, Dedicated.mode(state(true, true, true, true, false)), "locked is operational");
                eq(Dedicated.Action.ENTER_LOCK_TASK, Dedicated.onVisible(state(true, true, true, false, false)), "enter");
                eq(Dedicated.Action.NONE, Dedicated.onVisible(state(true, true, true, true, false)), "already locked: no second entry");
            }
        });
        test("dedicated: a policy that cannot be applied degrades to the ordinary display, never to a half lock", new TestMain.Body() {
            public void run() {
                eq(Dedicated.Mode.DEGRADED, Dedicated.mode(state(true, true, false, false, false)), "not authorised");
                eq(Dedicated.Action.NONE, Dedicated.onVisible(state(true, true, false, false, false)), "no lock attempt");
                eq(Dedicated.Mode.DEGRADED, Dedicated.mode(state(false, true, false, false, false)), "owner lost");
                eq(Dedicated.Action.NONE, Dedicated.onVisible(state(false, true, true, false, false)), "no lock without ownership");
            }
        });
        test("dedicated: an authorised maintenance session leaves lock task and is not locked again by the app returning", new TestMain.Body() {
            public void run() {
                eq(Dedicated.Mode.MAINTENANCE, Dedicated.mode(state(true, true, true, true, true)), "mode");
                eq(Dedicated.Action.LEAVE_LOCK_TASK, Dedicated.onVisible(state(true, true, true, true, true)), "leave");
                eq(Dedicated.Action.NONE, Dedicated.onVisible(state(true, true, true, false, true)), "stays free during maintenance");
            }
        });
        test("dedicated: turning dedicated mode off while locked releases the lock", new TestMain.Body() {
            public void run() {
                eq(Dedicated.Action.LEAVE_LOCK_TASK, Dedicated.onVisible(state(true, false, true, true, false)), "leave");
            }
        });
        test("dedicated: after a process restart the lock is restored from the persisted flag", new TestMain.Body() {
            public void run() {
                // a new process starts outside lock task with the flag still set: that is exactly ENTER_LOCK_TASK
                eq(Dedicated.Action.ENTER_LOCK_TASK, Dedicated.onVisible(state(true, true, true, false, false)), "restored");
            }
        });
        test("dedicated: lock-task also admits the system UI so the USB permission dialog can show (found on the ZenPad)", new TestMain.Body() {
            public void run() {
                eq(Arrays.asList("local.cue.display", "com.android.systemui"), Arrays.asList(Dedicated.lockTaskPackages("local.cue.display")), "own package first, then the one system package");
                eq(2, Dedicated.lockTaskPackages("x.y").length, "nothing else is ever admitted");
            }
        });
        test("dedicated: the USB permission dialog is not requested during the first seconds of a dedicated start", new TestMain.Body() {
            public void run() {
                yes(Dedicated.mayRequestPermission(false, 0), "an ordinary display asks at once, as before");
                yes(!Dedicated.mayRequestPermission(true, 0), "dedicated: wait for the attach event");
                yes(!Dedicated.mayRequestPermission(true, Dedicated.PERMISSION_DELAY_MS - 1), "still waiting");
                yes(Dedicated.mayRequestPermission(true, Dedicated.PERMISSION_DELAY_MS), "then ask");
            }
        });
        test("dedicated: reader recovery relaunches only a visible app, never over a maintenance session, never in a loop", new TestMain.Body() {
            public void run() {
                yes(Dedicated.shouldRelaunch(true, false, true), "visible, allowed");
                yes(!Dedicated.shouldRelaunch(false, false, true), "the user left");
                yes(!Dedicated.shouldRelaunch(true, true, true), "maintenance session");
                yes(!Dedicated.shouldRelaunch(true, false, false), "loop guard");
            }
        });
        test("dedicated: a restarted process has no cached state to show as READY", new TestMain.Body() {
            public void run() {
                Receiver rx = new Receiver(0);
                StatusLink.View v = rx.evaluate(0);
                yes(!StatusLink.LIVE.equals(v.link), "a new process is not live: " + v.link);
                yes(v.payload == null, "no cached payload");
            }
        });
    }

    // -- local maintenance authorisation ---------------------------------------------------------------------------------
    static void maintenanceTests() {
        test("maintenance: nothing is configured by default, nothing can be authorised", new TestMain.Body() {
            public void run() {
                Maintenance m = new Maintenance(new MemStore(), "b", 10);
                yes(!m.configured(), "not configured");
                eq(Maintenance.Outcome.NOT_CONFIGURED, m.authorize("123456", 0), "no universal pin");
                eq(Maintenance.Outcome.NOT_CONFIGURED, m.authorize("", 0), "empty");
                yes(!m.active(0), "no session");
            }
        });
        test("maintenance: the pin is validated and stored only as a salted hash", new TestMain.Body() {
            public void run() {
                MemStore st = new MemStore();
                Maintenance m = new Maintenance(st, "b", 10);
                eq(Maintenance.PinResult.TOO_SHORT, m.setPin("12345", 0), "short");
                eq(Maintenance.PinResult.NOT_DIGITS, m.setPin("12ab56", 0), "letters");
                eq(Maintenance.PinResult.OK, m.setPin("246810", 0), "ok");
                for (String v : st.map.values()) {
                    yes(!v.contains("246810"), "the pin is not stored");
                }
                MemStore other = new MemStore();
                new Maintenance(other, "b", 10).setPin("246810", 0);
                yes(!st.get("maint.hash").equals(other.get("maint.hash")), "salted: equal pins give different hashes");
            }
        });
        test("maintenance: a wrong pin is refused and starts no session; the right pin does", new TestMain.Body() {
            public void run() {
                Maintenance m = maintenanceWithPin(new MemStore(), "123456");
                eq(Maintenance.Outcome.WRONG, m.authorize("654321", 1000), "wrong");
                yes(!m.active(1000), "no session after wrong pin");
                eq(Maintenance.Outcome.OK, m.authorize("123456", 2000), "right");
                yes(m.active(2000), "session");
                eq(Maintenance.SESSION_MS, m.remainingMs(2000), "full window at the start");
                eq(0L, m.remainingMs(2000 + Maintenance.SESSION_MS), "none when expired");
                yes(m.active(2000 + Maintenance.SESSION_MS - 1), "still inside the window");
                yes(!m.active(2000 + Maintenance.SESSION_MS), "expires");
                m.end();
                yes(!m.active(3000), "ended");
            }
        });
        test("maintenance: repeated wrong pins lock out, with growing delay, even for the right pin", new TestMain.Body() {
            public void run() {
                Maintenance m = maintenanceWithPin(new MemStore(), "123456");
                long t = 1000;
                for (int i = 0; i < Maintenance.FREE_ATTEMPTS; i++) {
                    eq(Maintenance.Outcome.WRONG, m.authorize("000000", t), "attempt " + i);
                }
                eq(Maintenance.Outcome.LOCKED, m.authorize("123456", t + 1), "locked even for the right pin");
                yes(m.lockedUntil(t + 1) > t + 1, "reports when it ends");
                long first = m.lockedUntil(t + 1);
                eq(t + Maintenance.BASE_LOCKOUT_MS, first, "first delay");
                eq(Maintenance.Outcome.WRONG, m.authorize("000000", first + 1), "another mistake after the delay");
                long second = m.lockedUntil(first + 2);
                yes(second - (first + 1) > first - t, "longer the second time: " + (second - (first + 1)));
                eq(Maintenance.Outcome.OK, m.authorize("123456", second + 1), "right pin after the second delay");
                for (int i = 0; i < 40; i++) {
                    m.authorize("000000", second + 100 + i * Maintenance.MAX_LOCKOUT_MS);
                }
                long now = second + 100 + 39 * Maintenance.MAX_LOCKOUT_MS;
                yes(m.lockedUntil(now + 1) - (now + 1) <= Maintenance.MAX_LOCKOUT_MS, "bounded");
            }
        });
        test("maintenance: a session does not survive a reboot even if the clock value looks valid", new TestMain.Body() {
            public void run() {
                MemStore st = new MemStore();
                Maintenance m = maintenanceWithPin(st, "123456");
                m.authorize("123456", 1000);
                yes(m.active(1500), "same boot");
                Maintenance afterReboot = new Maintenance(st, "boot-2", 10);
                yes(!afterReboot.active(1500), "other boot id: no session");
                yes(afterReboot.configured(), "the credential itself persists");
            }
        });
        test("maintenance: a pin can be changed only inside an authorised session", new TestMain.Body() {
            public void run() {
                Maintenance m = maintenanceWithPin(new MemStore(), "123456");
                eq(Maintenance.PinResult.NOT_AUTHORISED, m.setPin("999999", 5), "no session");
                m.authorize("123456", 10);
                eq(Maintenance.PinResult.OK, m.setPin("999999", 20), "inside the session");
                eq(Maintenance.Outcome.WRONG, m.authorize("123456", 30), "old pin gone");
                eq(Maintenance.Outcome.OK, m.authorize("999999", 40), "new pin");
            }
        });
        test("maintenance: the escape counts as tested only after a successful authorisation", new TestMain.Body() {
            public void run() {
                Maintenance m = maintenanceWithPin(new MemStore(), "123456");
                yes(!m.escapeTested(), "not yet");
                m.authorize("111111", 10);
                yes(!m.escapeTested(), "a wrong pin does not count");
                m.authorize("123456", 20);
                yes(m.escapeTested(), "now");
            }
        });
        test("maintenance: corrupt stored values never authorise anything", new TestMain.Body() {
            public void run() {
                MemStore st = new MemStore();
                maintenanceWithPin(st, "123456");
                st.put("maint.hash", "zz");
                st.put("maint.until", "not a number");
                Maintenance m = new Maintenance(st, "boot-1", 10);
                yes(!m.active(5), "garbled session is no session");
                eq(Maintenance.Outcome.WRONG, m.authorize("123456", 5), "garbled hash matches nothing");
            }
        });
    }

    // -- provisioning, dedicated mode and deprovisioning -----------------------------------------------------------------
    static void provisioningTests() {
        test("provisioning: dedicated mode is refused without device owner, credential, a tested escape or a session", new TestMain.Body() {
            public void run() {
                MemStore st = new MemStore();
                Maintenance m = new Maintenance(st, "boot-1", 10);
                FakePort p = new FakePort();
                p.owner = false;
                Provisioning.Result r = Provisioning.enable(p, m, st, 0);
                yes(!r.ok && r.reason.contains("device owner"), r.reason);
                p.owner = true;
                r = Provisioning.enable(p, m, st, 0);
                yes(!r.ok && r.reason.contains("credential"), r.reason);
                m.setPin("123456", 0);
                r = Provisioning.enable(p, m, st, 0);
                yes(!r.ok && r.reason.contains("tested"), r.reason);
                m.authorize("123456", 10);
                m.end();
                r = Provisioning.enable(p, m, st, 20);
                yes(!r.ok && r.reason.contains("authoris"), r.reason);
                yes(p.calls.isEmpty(), "nothing was applied by any refusal: " + p.calls);
                yes(!Provisioning.enabled(st), "flag untouched");
            }
        });
        test("provisioning: enabling applies the policies and sets the persisted flag last", new TestMain.Body() {
            public void run() {
                MemStore st = new MemStore();
                Maintenance m = maintenanceWithPin(st, "123456");
                FakePort p = readyPort(st, m);
                Provisioning.Result r = Provisioning.enable(p, m, st, 2000);
                yes(r.ok, r.reason);
                yes(p.lockTaskAuthorized && p.persistentHome, "policies applied");
                yes(Provisioning.enabled(st), "flag set");
            }
        });
        test("provisioning: a package that is not actually authorised for lock task is never entered", new TestMain.Body() {
            public void run() {
                MemStore st = new MemStore();
                Maintenance m = maintenanceWithPin(st, "123456");
                FakePort p = readyPort(st, m);
                p.refuseLockTaskAuthorisation = true;
                Provisioning.Result r = Provisioning.enable(p, m, st, 2000);
                yes(!r.ok, "refused");
                yes(!Provisioning.enabled(st), "flag not set");
                yes(!p.persistentHome && !p.lockTaskAuthorized, "rolled back: " + p.calls);
            }
        });
        test("provisioning: a policy failing half way is rolled back and leaves the ordinary display", new TestMain.Body() {
            public void run() {
                MemStore st = new MemStore();
                Maintenance m = maintenanceWithPin(st, "123456");
                FakePort p = readyPort(st, m);
                p.failHome = true;
                Provisioning.Result r = Provisioning.enable(p, m, st, 2000);
                yes(!r.ok && r.reason.contains("home refused"), r.reason);
                yes(!p.lockTaskAuthorized && !p.persistentHome, "nothing left applied: " + p.calls);
                yes(!Provisioning.enabled(st), "flag not set");
            }
        });
        test("provisioning: leftovers of an interrupted enable are cleaned up when the flag was never set", new TestMain.Body() {
            public void run() {
                MemStore st = new MemStore();
                FakePort p = new FakePort();
                p.lockTaskAuthorized = true;
                p.persistentHome = true;                 // the process died after applying, before setting the flag
                Provisioning.Result r = Provisioning.reconcile(p, st);
                yes(r.ok, r.reason);
                yes(!p.lockTaskAuthorized && !p.persistentHome, "cleaned");
                p.calls.clear();
                Provisioning.reconcile(p, st);
                yes(p.calls.isEmpty(), "idempotent: nothing more to do " + p.calls);
            }
        });
        test("provisioning: reconcile leaves a consistent dedicated configuration alone and never throws on a lost owner", new TestMain.Body() {
            public void run() {
                MemStore st = new MemStore();
                Maintenance m = maintenanceWithPin(st, "123456");
                FakePort p = readyPort(st, m);
                Provisioning.enable(p, m, st, 2000);
                p.calls.clear();
                yes(Provisioning.reconcile(p, st).ok, "consistent");
                eq(Arrays.asList("home=true"), p.calls, "only the idempotent HOME re-registration (Android drops it when the APK is replaced)");
                yes(p.lockTaskAuthorized && p.persistentHome, "still dedicated");
                p.owner = false;                         // ownership lost by other means
                yes(Provisioning.reconcile(p, st).ok, "no exception, ordinary display");
            }
        });
        test("provisioning: disabling clears the flag first so nothing re-locks, then the policies", new TestMain.Body() {
            public void run() {
                MemStore st = new MemStore();
                Maintenance m = maintenanceWithPin(st, "123456");
                FakePort p = readyPort(st, m);
                Provisioning.enable(p, m, st, 2000);
                p.inLockTask = true;
                Provisioning.Result r = Provisioning.disable(p, st);
                yes(r.ok, r.reason);
                yes(!Provisioning.enabled(st) && !p.lockTaskAuthorized && !p.persistentHome && !p.inLockTask, "all undone");
                yes(p.calls.contains("leaveLockTask"), "leaves lock task: " + p.calls);
            }
        });
        test("deprovision: restores hidden packages and policies before relinquishing ownership", new TestMain.Body() {
            public void run() {
                MemStore st = new MemStore();
                Maintenance m = maintenanceWithPin(st, "123456");
                FakePort p = readyPort(st, m);
                p.installed.addAll(Arrays.asList("com.example.game", "com.example.books"));
                Provisioning.enable(p, m, st, 2000);
                PackagePolicy.apply(PackagePolicy.plan(Arrays.asList("com.example.game", "com.example.books"), p, Collections0.<String>none()), p, st);
                yes(p.hidden.size() == 2, "hidden");
                p.calls.clear();
                Provisioning.Result r = Provisioning.deprovision(p, st);
                yes(r.ok, r.reason);
                yes(p.hidden.isEmpty(), "unhidden");
                yes(!p.persistentHome && !p.lockTaskAuthorized, "policies removed");
                yes(p.ownerCleared, "owner relinquished");
                yes(p.calls.get(p.calls.size() - 1).equals("relinquish"), "relinquishing is the very last step: " + p.calls);
                yes(!Provisioning.enabled(st), "flag cleared");
            }
        });
        test("deprovision: if a package cannot be restored, ownership is NOT relinquished and the problem is reported", new TestMain.Body() {
            public void run() {
                MemStore st = new MemStore();
                Maintenance m = maintenanceWithPin(st, "123456");
                FakePort p = readyPort(st, m);
                p.installed.add("com.example.game");
                PackagePolicy.apply(PackagePolicy.plan(Arrays.asList("com.example.game"), p, Collections0.<String>none()), p, st);
                p.failUnhide.add("com.example.game");
                Provisioning.Result r = Provisioning.deprovision(p, st);
                yes(!r.ok && r.reason.contains("com.example.game"), r.reason);
                yes(!p.ownerCleared && p.owner, "still owner, so it can be retried");
                p.failUnhide.clear();
                r = Provisioning.deprovision(p, st);
                yes(r.ok && p.ownerCleared, "retry succeeds: " + r.reason);
            }
        });
        test("deprovision: a refusal to relinquish is reported and leaves a working, undedicated display", new TestMain.Body() {
            public void run() {
                MemStore st = new MemStore();
                Maintenance m = maintenanceWithPin(st, "123456");
                FakePort p = readyPort(st, m);
                Provisioning.enable(p, m, st, 2000);
                p.failRelinquish = true;
                Provisioning.Result r = Provisioning.deprovision(p, st);
                yes(!r.ok, "reported");
                yes(!Provisioning.enabled(st) && !p.persistentHome, "dedicated policies are already off");
            }
        });
    }

    /** Java 8 has no Collections.emptySet with a type witness in this style; keep call sites short. */
    static final class Collections0 {
        static <T> Set<T> none() {
            return new HashSet<T>();
        }
    }

    // -- selective hiding ------------------------------------------------------------------------------------------------
    static void packageTests() {
        test("hiding: the allowlist ignores comments and blanks and names every bad line", new TestMain.Body() {
            public void run() {
                List<String> problems = new ArrayList<String>();
                List<String> l = PackagePolicy.parseAllowlist("# games\ncom.example.game\n\n  com.example.books  # trailing\nNot A Package\ncom.example.game\n..bad\n", problems);
                eq(Arrays.asList("com.example.game", "com.example.books"), l, "valid, deduplicated, in order");
                eq(2, problems.size(), "two bad lines: " + problems);
            }
        });
        test("hiding: packages needed by the system or by maintenance are protected by name and by role", new TestMain.Body() {
            public void run() {
                for (String p : new String[] {"android", "com.android.systemui", "com.android.settings", "com.android.packageinstaller",
                        "com.android.providers.settings", "com.android.shell", "local.cue.display", "com.android.inputmethod.latin"}) {
                    yes(PackagePolicy.protectedByName(p), p);
                }
                yes(!PackagePolicy.protectedByName("com.example.game"), "an ordinary app");
                yes(!PackagePolicy.protectedByName("com.asus.something"), "a vendor name alone neither protects nor condemns");
            }
        });
        test("hiding: only listed, installed, unprotected, visible packages are planned; unknown ones are never touched", new TestMain.Body() {
            public void run() {
                FakePort p = new FakePort();
                p.installed.addAll(Arrays.asList("com.example.game", "com.example.books", "com.android.settings", "com.example.launcher", "com.example.unlisted"));
                p.hidden.add("com.example.books");
                Set<String> role = new HashSet<String>(Arrays.asList("com.example.launcher"));
                PackagePolicy.Plan plan = PackagePolicy.plan(Arrays.asList("com.example.game", "com.example.books", "com.android.settings",
                        "com.example.launcher", "com.example.missing"), p, role);
                eq(Arrays.asList("com.example.game"), plan.hide, "hide");
                eq(Arrays.asList("com.example.books"), plan.alreadyHidden, "already hidden is not ours to restore");
                eq(Arrays.asList("com.example.missing"), plan.absent, "absent");
                eq(2, plan.refused.size(), "settings and the launcher are refused: " + plan.refused);
                yes(!plan.hide.contains("com.example.unlisted"), "unlisted never planned");
            }
        });
        test("hiding: a batch is small and the rest is deferred", new TestMain.Body() {
            public void run() {
                FakePort p = new FakePort();
                List<String> all = new ArrayList<String>();
                for (int i = 0; i < PackagePolicy.MAX_BATCH + 3; i++) {
                    all.add("com.example.app" + i);
                    p.installed.add("com.example.app" + i);
                }
                PackagePolicy.Plan plan = PackagePolicy.plan(all, p, Collections0.<String>none());
                eq(PackagePolicy.MAX_BATCH, plan.hide.size(), "batch");
                eq(3, plan.deferred.size(), "deferred");
            }
        });
        test("hiding: the journal is written before each change so a crash leaves it restorable", new TestMain.Body() {
            public void run() {
                final MemStore st = new MemStore();
                FakePort p = new FakePort() {
                    public void setHidden(String pkg, boolean h) {
                        if (h) {
                            yes(PackagePolicy.journal(st).contains(pkg), "journalled before the change: " + pkg);
                        }
                        super.setHidden(pkg, h);
                    }
                };
                p.installed.add("com.example.game");
                Provisioning.Result r = PackagePolicy.apply(PackagePolicy.plan(Arrays.asList("com.example.game"), p, Collections0.<String>none()), p, st);
                yes(r.ok, r.reason);
                eq(Arrays.asList("com.example.game"), PackagePolicy.journal(st), "journal keeps what Cue hid");
            }
        });
        test("hiding: a batch that fails part way is restored, not left half hidden", new TestMain.Body() {
            public void run() {
                MemStore st = new MemStore();
                FakePort p = new FakePort();
                p.installed.addAll(Arrays.asList("com.example.a", "com.example.b", "com.example.c"));
                p.failHide.add("com.example.c");
                Provisioning.Result r = PackagePolicy.apply(PackagePolicy.plan(Arrays.asList("com.example.a", "com.example.b", "com.example.c"), p, Collections0.<String>none()), p, st);
                yes(!r.ok, "reported");
                yes(p.hidden.isEmpty(), "rolled back: " + p.hidden);
                yes(PackagePolicy.journal(st).isEmpty(), "journal empty again");
            }
        });
        test("hiding: restore brings back exactly what Cue hid and keeps what was already hidden before", new TestMain.Body() {
            public void run() {
                MemStore st = new MemStore();
                FakePort p = new FakePort();
                p.installed.addAll(Arrays.asList("com.example.mine", "com.example.theirs"));
                p.hidden.add("com.example.theirs");
                PackagePolicy.apply(PackagePolicy.plan(Arrays.asList("com.example.mine", "com.example.theirs"), p, Collections0.<String>none()), p, st);
                yes(p.hidden.contains("com.example.mine"), "hidden by us");
                Provisioning.Result r = PackagePolicy.restoreAll(p, st);
                yes(r.ok, r.reason);
                yes(!p.hidden.contains("com.example.mine"), "restored");
                yes(p.hidden.contains("com.example.theirs"), "someone else's state untouched");
                yes(PackagePolicy.journal(st).isEmpty(), "journal cleared");
            }
        });
        test("hiding: a package that was uninstalled meanwhile does not block restoration", new TestMain.Body() {
            public void run() {
                MemStore st = new MemStore();
                FakePort p = new FakePort();
                p.installed.add("com.example.gone");
                PackagePolicy.apply(PackagePolicy.plan(Arrays.asList("com.example.gone"), p, Collections0.<String>none()), p, st);
                p.installed.clear();
                p.hidden.clear();
                yes(PackagePolicy.restoreAll(p, st).ok, "ok");
                yes(PackagePolicy.journal(st).isEmpty(), "dropped");
            }
        });
        test("hiding: without device owner nothing is hidden", new TestMain.Body() {
            public void run() {
                FakePort p = new FakePort();
                p.owner = false;
                p.installed.add("com.example.game");
                Provisioning.Result r = PackagePolicy.apply(PackagePolicy.plan(Arrays.asList("com.example.game"), p, Collections0.<String>none()), p, new MemStore());
                yes(!r.ok && p.calls.isEmpty(), "refused: " + r.reason);
            }
        });
    }

    // -- restart loop guard ----------------------------------------------------------------------------------------------
    static void restartTests() {
        test("restart guard: a few recoveries are allowed, a loop is not, and the window moves on", new TestMain.Body() {
            public void run() {
                MemStore st = new MemStore();
                for (int i = 0; i < RestartGuard.MAX_IN_WINDOW; i++) {
                    yes(RestartGuard.allow(st, 1000 + i), "restart " + i);
                }
                yes(!RestartGuard.allow(st, 1000 + RestartGuard.MAX_IN_WINDOW), "loop refused");
                yes(RestartGuard.allow(st, 1000 + RestartGuard.WINDOW_MS + 100), "allowed again after the window");
            }
        });
        test("restart guard: garbled history or a clock that went backwards never blocks recovery for ever", new TestMain.Body() {
            public void run() {
                MemStore st = new MemStore();
                st.put("restart.times", "garbage,,99999999999");
                yes(RestartGuard.allow(st, 10), "garbled history ignored");
                st.put("restart.times", "5000000,5000001,5000002");
                yes(RestartGuard.allow(st, 10), "times from a previous boot are discarded");
            }
        });
    }

    // -- the maintenance entry gesture -----------------------------------------------------------------------------------
    static void tapTests() {
        test("gesture: only a deliberate rapid run of taps opens the maintenance PIN screen", new TestMain.Body() {
            public void run() {
                TapSequence t = new TapSequence();
                boolean opened = false;
                for (int i = 0; i < TapSequence.TAPS - 1; i++) {
                    opened |= t.tap(1000 + i * 200L);
                }
                yes(!opened, "one tap short");
                yes(t.tap(1000 + (TapSequence.TAPS - 1) * 200L), "the last tap of a rapid run");
                yes(!t.tap(1000 + TapSequence.TAPS * 200L), "the counter starts over");
            }
        });
        test("gesture: slow or scattered taps never add up", new TestMain.Body() {
            public void run() {
                TapSequence t = new TapSequence();
                boolean opened = false;
                for (int i = 0; i < 40; i++) {
                    opened |= t.tap(i * (TapSequence.WINDOW_MS / 3 + 1L) * 2);   // every tap far apart from the next
                }
                yes(!opened, "never opened by a casual touch");
            }
        });
    }
}
