package local.cue.display;

import java.util.ArrayList;
import java.util.Arrays;
import java.util.List;

import static local.cue.display.DedicatedTests.FakePort;
import static local.cue.display.DedicatedTests.MemStore;
import static local.cue.display.TestMain.eq;
import static local.cue.display.TestMain.test;
import static local.cue.display.TestMain.yes;

/**
 * Review remediation (PR 16): privileged actions are authorised when they run, persistence failures are never silent,
 * rollback and restoration report what really happened, the dedicated state separates what was asked from what is
 * observable, and recovery after a stuck reader is bounded. JVM decisions over fakes; nothing here is evidence about the
 * tablet (see docs/DISPLAY-PROVISIONING.md, "Remediation validation").
 */
final class RemediationTests {
    private RemediationTests() {
    }

    /** A clock the test moves by hand. */
    static final class Clock implements MaintenanceActions.Clock {
        long t = 1000;

        public long now() {
            return t;
        }
    }

    static final class Rig {
        final MemStore st = new MemStore();
        final Clock clock = new Clock();
        final Maintenance m = new Maintenance(st, "boot-1", 10);
        final FakePort port = new FakePort();
        final MaintenanceActions act = new MaintenanceActions(port, st, m, clock);

        Rig withSession() {
            yes(m.setPin("123456", clock.t) == Maintenance.PinResult.OK, "pin");
            yes(m.authorize("123456", clock.t) == Maintenance.Outcome.OK, "session");
            port.installed.addAll(Arrays.asList("com.example.a", "com.example.b"));
            return this;
        }

        void expire() {
            clock.t += Maintenance.SESSION_MS + 1;
        }
    }

    static void run() {
        authorisationTests();
        persistenceTests();
        rollbackTests();
        stateTests();
        recoveryTests();
        resetTests();
        reconcileStateTests();
    }

    // -- P1: authorisation is checked when the action runs ------------------------------------------------------------------
    static void authorisationTests() {
        test("authorisation: every privileged action works inside a live session", new TestMain.Body() {
            public void run() {
                Rig r = new Rig().withSession();
                yes(r.act.mayOpenExternal().ok, "settings");
                yes(r.act.enableDedicated().ok, "enable");
                yes(r.act.disableDedicated().ok, "disable");
                PackagePolicy.Plan plan = r.act.planHiding(Arrays.asList("com.example.a"), java.util.Collections.<String>emptySet());
                yes(r.act.hide(plan).ok, "hide");
                yes(r.act.restore().ok, "restore");
                yes(r.act.changePin("654321").ok, "change pin");
                yes(r.act.deprovision().ok, "deprovision");
            }
        });
        test("authorisation: after expiry no privileged action does anything", new TestMain.Body() {
            public void run() {
                Rig r = new Rig().withSession();
                r.port.owner = true;
                final PackagePolicy.Plan plan = r.act.planHiding(Arrays.asList("com.example.a"), java.util.Collections.<String>emptySet());
                r.expire();
                r.port.calls.clear();
                int writesBefore = r.st.writes;
                List<Provisioning.Result> all = new ArrayList<Provisioning.Result>();
                all.add(r.act.mayOpenExternal());
                all.add(r.act.enableDedicated());
                all.add(r.act.disableDedicated());
                all.add(r.act.hide(plan));
                all.add(r.act.restore());
                all.add(r.act.changePin("654321"));
                all.add(r.act.deprovision());
                for (Provisioning.Result x : all) {
                    yes(!x.ok && x.reason.contains("expired"), "refused with the reason: " + x.reason);
                }
                yes(r.port.calls.isEmpty(), "no policy call was made: " + r.port.calls);
                eq(writesBefore, r.st.writes, "nothing was written");
                yes(!r.port.owner == false, "owner untouched");
            }
        });
        test("authorisation: a confirmation opened before expiry and confirmed after it is refused", new TestMain.Body() {
            public void run() {
                Rig r = new Rig().withSession();
                PackagePolicy.Plan plan = r.act.planHiding(Arrays.asList("com.example.a"), java.util.Collections.<String>emptySet());
                eq(1, plan.hide.size(), "the dialog showed this plan");
                r.clock.t += Maintenance.SESSION_MS - 1000;          // the operator walks away
                r.clock.t += 2000;                                    // and confirms late
                Provisioning.Result late = r.act.hide(plan);
                yes(!late.ok && r.port.hidden.isEmpty(), "nothing was hidden: " + late.reason);
                yes(PackagePolicy.journal(r.st).isEmpty(), "and nothing was journalled");
            }
        });
        test("authorisation: explicit end of the session stops every action at once, and a failed end is reported", new TestMain.Body() {
            public void run() {
                Rig r = new Rig().withSession();
                yes(r.act.endSession().ok, "ended");
                yes(!r.act.restore().ok, "refused after the end");
                Rig bad = new Rig().withSession();
                bad.st.failWrites = true;
                Provisioning.Result e = bad.act.endSession();
                yes(!e.ok && e.reason.contains("expire"), "a session that could not be ended says when it will expire: " + e.reason);
                yes(!bad.act.restore().ok, "this instance no longer acts on it");
            }
        });
        test("authorisation: a session survives a process restart in the same boot and not a reboot", new TestMain.Body() {
            public void run() {
                Rig r = new Rig().withSession();
                Maintenance restarted = new Maintenance(r.st, "boot-1", 10);
                yes(restarted.active(r.clock.t + 10), "same boot: still authorised");
                Maintenance rebooted = new Maintenance(r.st, "boot-2", 10);
                yes(!rebooted.active(r.clock.t + 10), "another boot: void");
                yes(!new MaintenanceActions(r.port, r.st, rebooted, r.clock).restore().ok, "and refused");
            }
        });
        test("authorisation: the expiry time is known so Cue can be brought back, and the lock returns when Cue is visible again", new TestMain.Body() {
            public void run() {
                Rig r = new Rig().withSession();
                eq(r.clock.t + Maintenance.SESSION_MS, r.m.expiresAt(r.clock.t), "deadline");
                r.expire();
                eq(0L, r.m.expiresAt(r.clock.t), "none after expiry");
                // with the session gone the same visible state is no longer maintenance: lock-task is entered again
                eq(Dedicated.Action.ENTER_LOCK_TASK, Dedicated.onVisible(new Dedicated.State(true, true, true, false, r.m.active(r.clock.t), true, true)), "relock");
            }
        });
    }

    // -- P1: persistence failures are explicit ---------------------------------------------------------------------------------
    static void persistenceTests() {
        test("persistence: a PIN that cannot be saved is reported and nothing is configured", new TestMain.Body() {
            public void run() {
                MemStore st = new MemStore();
                st.failWrites = true;
                Maintenance m = new Maintenance(st, "b", 10);
                eq(Maintenance.PinResult.STORAGE_ERROR, m.setPin("123456", 0), "reported");
                yes(!m.configured(), "still not configured");
            }
        });
        test("persistence: no authorisation unless the session itself was saved", new TestMain.Body() {
            public void run() {
                MemStore st = new MemStore();
                Maintenance m = new Maintenance(st, "b", 10);
                m.setPin("123456", 0);
                st.failWrites = true;
                eq(Maintenance.Outcome.STORAGE_ERROR, m.authorize("123456", 10), "right pin, nothing saved");
                yes(!m.active(11) && !m.escapeTested(), "no session, escape not counted");
            }
        });
        test("persistence: a torn session write leaves no live session behind", new TestMain.Body() {
            public void run() {
                for (int torn = 0; torn < 5; torn++) {
                    MemStore st = new MemStore();
                    Maintenance m = new Maintenance(st, "b", 10);
                    m.setPin("123456", 0);
                    st.tornAfter = torn;
                    Maintenance.Outcome o = m.authorize("123456", 10);
                    st.tornAfter = -1;
                    yes(o != Maintenance.Outcome.OK, "reported as failure at " + torn);
                    yes(!m.active(11), "no session left at " + torn);
                }
            }
        });
        test("persistence: a wrong PIN whose failure cannot be counted is never turned into a free retry", new TestMain.Body() {
            public void run() {
                MemStore st = new MemStore();
                Maintenance m = new Maintenance(st, "b", 10);
                m.setPin("123456", 0);
                st.failWrites = true;
                eq(Maintenance.Outcome.STORAGE_ERROR, m.authorize("000000", 5), "wrong pin, counter not saved");
            }
        });
        test("persistence: if the journal cannot be written nothing is hidden and the batch so far is undone", new TestMain.Body() {
            public void run() {
                Rig r = new Rig().withSession();
                r.port.installed.add("com.example.c");
                PackagePolicy.Plan plan = r.act.planHiding(Arrays.asList("com.example.a", "com.example.b", "com.example.c"), java.util.Collections.<String>emptySet());
                r.st.failAtWrite = r.st.writes + 2;                   // third journal write fails
                Provisioning.Result res = r.act.hide(plan);
                yes(!res.ok, "reported");
                yes(r.port.hidden.isEmpty(), "nothing remains hidden: " + r.port.hidden);
                yes(!r.port.calls.contains("hide com.example.c"), "the unjournalled package was never touched");
            }
        });
        test("persistence: a journal update that fails after restoration keeps the entries so a retry is safe", new TestMain.Body() {
            public void run() {
                Rig r = new Rig().withSession();
                r.act.hide(r.act.planHiding(Arrays.asList("com.example.a"), java.util.Collections.<String>emptySet()));
                r.st.failWrites = true;
                Provisioning.Result first = r.act.restore();
                yes(!first.ok && first.reason.contains("journal"), "reported: " + first.reason);
                yes(!r.port.hidden.contains("com.example.a"), "the package itself came back");
                eq(Arrays.asList("com.example.a"), PackagePolicy.journal(r.st), "entry kept");
                r.st.failWrites = false;
                yes(r.act.restore().ok, "retry succeeds");
                yes(PackagePolicy.journal(r.st).isEmpty(), "journal cleared");
            }
        });
        test("persistence: enabling dedicated mode that cannot be saved is rolled back and says so", new TestMain.Body() {
            public void run() {
                Rig r = new Rig().withSession();
                r.st.failAtWrite = r.st.writes;                        // the flag write is the next write
                Provisioning.Result res = r.act.enableDedicated();
                yes(!res.ok && res.reason.contains("not saved"), res.reason);
                yes(!Provisioning.enabled(r.st), "flag not set");
                yes(!r.port.lockTaskAuthorized && !r.port.persistentHome, "policies rolled back");
            }
        });
        test("persistence: if the rollback after a failed save also fails the report names what is outstanding", new TestMain.Body() {
            public void run() {
                Rig r = new Rig().withSession();
                r.st.failAtWrite = r.st.writes;
                r.port.failHomeOff = true;
                Provisioning.Result res = r.act.enableDedicated();
                yes(!res.ok && res.partial && res.reason.contains("INCOMPLETE"), res.reason);
                yes(res.outstanding.contains("persistent HOME"), "outstanding: " + res.outstanding);
                // the next start repairs it, because the flag was never set
                r.port.failHomeOff = false;
                yes(Provisioning.reconcile(r.port, r.st).ok && !r.port.persistentHome, "reconcile cleans up");
            }
        });
        test("persistence: disabling does not touch the policies when the flag cannot be cleared", new TestMain.Body() {
            public void run() {
                Rig r = new Rig().withSession();
                r.act.enableDedicated();
                r.port.calls.clear();
                r.st.failWrites = true;
                Provisioning.Result res = r.act.disableDedicated();
                yes(!res.ok && res.reason.contains("still enabled"), res.reason);
                yes(r.port.calls.isEmpty(), "policies untouched, so the state stays consistent: " + r.port.calls);
                yes(Provisioning.enabled(r.st), "flag still set");
            }
        });
        test("persistence: whichever write fails during enabling, success is only reported when everything holds", new TestMain.Body() {
            public void run() {
                for (int n = 0; n < 4; n++) {
                    Rig r = new Rig().withSession();
                    r.st.failAtWrite = r.st.writes + n;
                    Provisioning.Result res = r.act.enableDedicated();
                    if (res.ok) {
                        yes(Provisioning.enabled(r.st) && r.port.lockTaskAuthorized && r.port.persistentHome, "consistent success at " + n);
                    } else {
                        yes(!Provisioning.enabled(r.st), "no flag after failure at " + n);
                        yes(!r.port.lockTaskAuthorized && !r.port.persistentHome, "policies off after failure at " + n);
                    }
                }
            }
        });
        test("persistence: the relaunch guard never blocks recovery because it could not write", new TestMain.Body() {
            public void run() {
                MemStore st = new MemStore();
                st.failWrites = true;
                RestartGuard.Plan p = RestartGuard.plan(st, 5000, true, false);
                yes(p.kill && p.relaunch && !p.held, "the PR 14 recovery does not depend on the bookkeeping");
            }
        });
    }

    // -- P2: rollback and restoration tell the truth ------------------------------------------------------------------------
    static void rollbackTests() {
        test("rollback: a hiding batch that fails and cannot be fully undone is a PARTIAL result naming the packages", new TestMain.Body() {
            public void run() {
                Rig r = new Rig().withSession();
                r.port.installed.add("com.example.c");
                r.port.failHide.add("com.example.c");
                r.port.failUnhide.add("com.example.a");
                Provisioning.Result res = r.act.hide(r.act.planHiding(Arrays.asList("com.example.a", "com.example.b", "com.example.c"), java.util.Collections.<String>emptySet()));
                yes(!res.ok && res.partial, "partial: " + res.reason);
                eq(Arrays.asList("com.example.a"), res.outstanding, "still hidden");
                eq(Arrays.asList("com.example.a"), PackagePolicy.journal(r.st), "kept in the journal for a retry");
                r.port.failUnhide.clear();
                yes(r.act.restore().ok && r.port.hidden.isEmpty(), "retry restores it");
            }
        });
        test("rollback: partial restoration is reported, keeps what failed, and repeating it is idempotent", new TestMain.Body() {
            public void run() {
                Rig r = new Rig().withSession();
                r.act.hide(r.act.planHiding(Arrays.asList("com.example.a", "com.example.b"), java.util.Collections.<String>emptySet()));
                r.port.failUnhide.add("com.example.b");
                Provisioning.Result res = r.act.restore();
                yes(!res.ok && res.partial && res.outstanding.equals(Arrays.asList("com.example.b")), res.reason);
                eq(Arrays.asList("com.example.b"), PackagePolicy.journal(r.st), "only the failed one remains");
                r.port.failUnhide.clear();
                yes(r.act.restore().ok, "second attempt");
                r.port.calls.clear();
                yes(r.act.restore().ok && r.port.calls.isEmpty(), "third attempt does nothing: " + r.port.calls);
            }
        });
        test("rollback: a package that stays hidden although Android said yes is a failure, not a success", new TestMain.Body() {
            public void run() {
                Rig r = new Rig().withSession();
                r.act.hide(r.act.planHiding(Arrays.asList("com.example.a"), java.util.Collections.<String>emptySet()));
                r.port.stickyHidden = true;
                Provisioning.Result res = r.act.restore();
                yes(!res.ok && res.outstanding.contains("com.example.a"), res.reason);
                eq(Arrays.asList("com.example.a"), PackagePolicy.journal(r.st), "journal kept");
            }
        });
        test("rollback: lock-task that does not end is a failure and never reported as removed", new TestMain.Body() {
            public void run() {
                Rig r = new Rig().withSession();
                r.act.enableDedicated();
                r.port.inLockTask = true;
                r.port.stickyLock = true;
                Provisioning.Result res = r.act.disableDedicated();
                yes(!res.ok && res.reason.contains("lock-task"), res.reason);
                yes(!res.reason.contains("policies removed"), "no false claim");
            }
        });
        test("rollback: a lock-task list that silently keeps the package is a failure", new TestMain.Body() {
            public void run() {
                Rig r = new Rig().withSession();
                r.act.enableDedicated();
                r.port.ignoreLockTaskRemoval = true;
                Provisioning.Result res = r.act.disableDedicated();
                yes(!res.ok && res.reason.contains("lock-task list"), res.reason);
            }
        });
        test("rollback: a persistent HOME that cannot be removed stops deprovisioning with ownership kept", new TestMain.Body() {
            public void run() {
                Rig r = new Rig().withSession();
                r.act.enableDedicated();
                r.port.failHomeOff = true;
                Provisioning.Result res = r.act.deprovision();
                yes(!res.ok && r.port.owner && !r.port.ownerCleared, res.reason);
                yes(res.reason.contains("ownership kept"), res.reason);
            }
        });
        test("rollback: ownership that is still there after relinquishing is never called unmanaged", new TestMain.Body() {
            public void run() {
                Rig r = new Rig().withSession();
                r.port.silentOwnerKeep = true;
                Provisioning.Result res = r.act.deprovision();
                yes(!res.ok && res.reason.contains("still the device owner"), res.reason);
                yes(!res.reason.contains("unmanaged"), "no false claim: " + res.reason);
            }
        });
        test("rollback: deprovisioning is refused before anything changes if its flag cannot be cleared", new TestMain.Body() {
            public void run() {
                Rig r = new Rig().withSession();
                r.act.enableDedicated();
                r.port.calls.clear();
                r.st.failWrites = true;
                Provisioning.Result res = r.act.deprovision();
                yes(!res.ok && r.port.calls.isEmpty() && r.port.owner, res.reason);
            }
        });
        test("rollback: interrupted provisioning is repaired in both directions on the next start", new TestMain.Body() {
            public void run() {
                Rig r = new Rig().withSession();
                r.port.lockTaskAuthorized = true;                       // enable died before the flag
                yes(Provisioning.reconcile(r.port, r.st).ok && !r.port.lockTaskAuthorized, "leftovers removed");
                r.act.enableDedicated();
                r.port.lockTaskAuthorized = false;                      // flag set, policy lost (for example after an update)
                r.port.persistentHome = false;
                yes(Provisioning.reconcile(r.port, r.st).ok && r.port.lockTaskAuthorized && r.port.persistentHome, "policies reapplied");
            }
        });
    }

    // -- P2: what was asked versus what is observable --------------------------------------------------------------------------
    static Dedicated.State st(boolean owner, boolean enabled, boolean permitted, boolean inLock, boolean maint, boolean home, boolean reconcile) {
        return new Dedicated.State(owner, enabled, permitted, inLock, maint, home, reconcile);
    }

    static void stateTests() {
        test("state: disabled, requested, operational, maintenance and degraded are different things", new TestMain.Body() {
            public void run() {
                eq(Dedicated.Mode.MANAGED, Dedicated.mode(st(true, false, true, false, false, true, true)), "disabled");
                eq(Dedicated.Mode.REQUESTED, Dedicated.mode(st(true, true, true, false, false, true, true)), "requested: asked for, not locked yet");
                eq(Dedicated.Mode.OPERATIONAL, Dedicated.mode(st(true, true, true, true, false, true, true)), "operational: actually locked");
                eq(Dedicated.Mode.MAINTENANCE, Dedicated.mode(st(true, true, true, false, true, true, true)), "maintenance");
                eq(Dedicated.Mode.DEGRADED, Dedicated.mode(st(true, true, true, true, false, false, true)), "HOME component off although locked");
                eq(Dedicated.Mode.DEGRADED, Dedicated.mode(st(true, true, true, true, false, true, false)), "reconcile failed although locked");
            }
        });
        test("state: a degraded state names every problem and the display always admits what Android cannot tell", new TestMain.Body() {
            public void run() {
                List<String> p = Dedicated.problems(st(false, true, false, false, false, false, false));
                yes(p.size() == 4, "four independent problems: " + p);
                String text = Dedicated.describe(st(true, true, true, true, false, true, true));
                yes(text.contains("OPERATIONAL") && text.contains("cannot be verified"), "uncertainty stated: " + text);
                yes(Dedicated.describe(st(true, true, false, false, false, true, true)).contains("lock-task not permitted"), "reason listed");
            }
        });
        test("state: no lock is attempted while degraded and an existing lock is released if the owner is gone", new TestMain.Body() {
            public void run() {
                eq(Dedicated.Action.NONE, Dedicated.onVisible(st(true, true, true, false, false, true, false)), "degraded: no attempt");
                eq(Dedicated.Action.LEAVE_LOCK_TASK, Dedicated.onVisible(st(false, true, false, true, false, true, true)), "owner lost while locked");
            }
        });
    }

    // -- P2: bounded recovery -----------------------------------------------------------------------------------------------
    static void recoveryTests() {
        test("recovery: an ordinary stuck reader is recovered and relaunched", new TestMain.Body() {
            public void run() {
                RestartGuard.Plan p = RestartGuard.plan(new MemStore(), 5000, true, false);
                yes(p.kill && p.relaunch && !p.held, "recover");
            }
        });
        test("recovery: during maintenance or after the user left, the process is freed but not relaunched", new TestMain.Body() {
            public void run() {
                RestartGuard.Plan m = RestartGuard.plan(new MemStore(), 5000, true, true);
                yes(m.kill && !m.relaunch, "maintenance");
                RestartGuard.Plan gone = RestartGuard.plan(new MemStore(), 5000, false, false);
                yes(gone.kill && !gone.relaunch, "not visible");
            }
        });
        test("recovery: repeated kills inside a minute are held for a cooldown instead of becoming a loop, then resume", new TestMain.Body() {
            public void run() {
                MemStore st = new MemStore();
                for (int i = 0; i < RestartGuard.MAX_KILLS; i++) {
                    yes(RestartGuard.plan(st, 10000 + i, true, false).kill, "kill " + i);
                }
                RestartGuard.Plan held = RestartGuard.plan(st, 10000 + RestartGuard.MAX_KILLS, true, false);
                yes(held.held && !held.kill && !held.relaunch, "held, visibly");
                yes(RestartGuard.plan(st, 10000 + RestartGuard.WINDOW_MS + 100, true, false).kill, "recovery resumes after the window");
            }
        });
        test("recovery: relaunches are bounded separately from kills", new TestMain.Body() {
            public void run() {
                MemStore st = new MemStore();
                int relaunches = 0;
                for (int i = 0; i < RestartGuard.MAX_KILLS; i++) {
                    RestartGuard.Plan p = RestartGuard.plan(st, 20000 + i, true, false);
                    relaunches += p.relaunch ? 1 : 0;
                }
                yes(relaunches <= RestartGuard.MAX_IN_WINDOW, "never more than the relaunch budget: " + relaunches);
            }
        });
    }

    // -- the ADB-assisted PIN recovery -------------------------------------------------------------------------------------------
    static void resetTests() {
        test("recovery: resetting the credential removes only the credential and keeps every other recovery state", new TestMain.Body() {
            public void run() {
                Rig r = new Rig().withSession();
                r.act.enableDedicated();
                r.act.hide(r.act.planHiding(Arrays.asList("com.example.a"), java.util.Collections.<String>emptySet()));
                yes(r.m.resetCredential(), "reset");
                yes(!r.m.configured() && !r.m.active(r.clock.t), "no PIN, no session");
                yes(Provisioning.enabled(r.st), "dedicated flag kept");
                eq(Arrays.asList("com.example.a"), PackagePolicy.journal(r.st), "hiding journal kept");
                yes(r.m.escapeTested(), "the escape was tested before and stays tested");
                yes(r.m.wasResetByRecovery(), "the screen can tell the operator it happened");
                eq(Maintenance.PinResult.OK, r.m.setPin("222222", r.clock.t), "a new PIN can be set at once");
                yes(!r.m.wasResetByRecovery() || r.m.configured(), "configured again");
            }
        });
        test("recovery: a reset that cannot be saved says so", new TestMain.Body() {
            public void run() {
                Rig r = new Rig().withSession();
                r.st.failWrites = true;
                yes(!r.m.resetCredential(), "reported");
                yes(r.m.configured(), "unchanged");
            }
        });
    }

    // -- final remediation: a repaired configuration clears its stale reconcile failure, and says so truthfully -------------------
    private static Dedicated.State observe(Rig r, boolean inLock) {
        return Dedicated.observe(r.port, r.st, r.m.active(r.clock.now()), inLock);
    }

    static void reconcileStateTests() {
        test("reconcile state: a degraded kiosk repaired by disable and enable becomes lockable again without a restart", new TestMain.Body() {
            public void run() {
                Rig r = new Rig().withSession();
                r.st.put("dedicated.enabled", "1");                    // 1. dedicated mode requested
                r.port.refuseLockTaskAuthorisation = true;
                r.port.lockTaskAuthorized = true;
                yes(!Provisioning.reconcile(r.port, r.st).ok, "2. reconcile fails");
                r.m.end();
                r.m.authorize("123456", r.clock.t);                    // 4. maintenance (the session it was)
                eq(Dedicated.Mode.MAINTENANCE, Dedicated.mode(observe(r, false)), "4. maintenance takes precedence in the display");
                r.m.end();
                eq(Dedicated.Mode.DEGRADED, Dedicated.mode(observe(r, false)), "3. degraded while the failure stands");
                r.m.authorize("123456", r.clock.t);
                r.port.refuseLockTaskAuthorisation = false;            // the cause was repaired
                r.port.lockTaskAuthorized = false;
                yes(r.act.disableDedicated().ok, "5a. disable");
                yes(r.act.enableDedicated().ok, "5b. enable");
                eq("ok", Provisioning.lastReconcile(r.st), "6. the outcome was updated");
                yes(r.m.end(), "7. maintenance ends");
                yes(Dedicated.onVisible(observe(r, false)) == Dedicated.Action.ENTER_LOCK_TASK, "8. lock-task can be entered again");
                eq(Dedicated.Mode.REQUESTED, Dedicated.mode(observe(r, false)), "requested, not degraded");
                eq(Dedicated.Mode.OPERATIONAL, Dedicated.mode(observe(r, true)), "operational once locked");
            }
        });
        test("reconcile state: a failed repair keeps the actionable failure and stays degraded", new TestMain.Body() {
            public void run() {
                Rig r = new Rig().withSession();
                r.st.put("dedicated.enabled", "1");
                r.port.refuseLockTaskAuthorisation = true;
                Provisioning.reconcile(r.port, r.st);
                String before = Provisioning.lastReconcile(r.st);
                yes(before != null && !"ok".equals(before), "failed marker: " + before);
                yes(r.act.disableDedicated().ok, "disable");
                eq(before, Provisioning.lastReconcile(r.st), "a state change request does not clear a failure");
                Provisioning.Result res = r.act.enableDedicated();       // still refused
                yes(!res.ok, "enable fails: " + res.reason);
                String after = Provisioning.lastReconcile(r.st);
                yes(after != null && !"ok".equals(after) && after.contains("lock-task"), "failure information kept and current: " + after);
                yes(Dedicated.onVisible(observe(r, false)) == Dedicated.Action.NONE, "no lock is started");
            }
        });
        test("reconcile state: a repaired state that cannot be saved is a failed repair, the flag and the outcome are saved together", new TestMain.Body() {
            public void run() {
                Rig r = new Rig().withSession();
                r.st.put("reconcile.last", "lock-task is not permitted after re-applying the policy");
                r.st.failAtWrite = r.st.writes;                        // the combined flag and outcome write
                Provisioning.Result res = r.act.enableDedicated();
                yes(!res.ok && res.reason.contains("not saved"), res.reason);
                yes(!Provisioning.enabled(r.st), "flag not set");
                yes(!"ok".equals(Provisioning.lastReconcile(r.st)), "the outcome was not turned ok on its own");
                r.st.failAtWrite = -1;
                yes(r.act.enableDedicated().ok, "retry");
                eq("ok", Provisioning.lastReconcile(r.st), "now updated together with the flag");
            }
        });
        test("reconcile state: a successful reconcile whose outcome cannot be saved does not claim recovery", new TestMain.Body() {
            public void run() {
                Rig r = new Rig().withSession();
                r.st.put("dedicated.enabled", "1");
                r.st.put("reconcile.last", "old failure");
                r.st.failWrites = true;
                Provisioning.Result res = Provisioning.reconcile(r.port, r.st);
                yes(!res.ok && res.reason.contains("could not be saved"), res.reason);
                yes(r.port.lockTaskAuthorized && r.port.persistentHome, "the policies themselves were applied");
                r.st.failWrites = false;
                yes(Provisioning.reconcile(r.port, r.st).ok, "the next reconcile records it");
                eq("ok", Provisioning.lastReconcile(r.st), "outcome");
                int writes = r.st.writes;
                Provisioning.reconcile(r.port, r.st);
                eq(writes, r.st.writes, "an unchanged outcome is not rewritten");
            }
        });
        test("reconcile state: a failed reconcile alone still never releases a working kiosk", new TestMain.Body() {
            public void run() {
                Rig r = new Rig().withSession();
                r.m.end();
                r.st.put("dedicated.enabled", "1");
                r.st.put("reconcile.last", "something failed");
                r.port.lockTaskAuthorized = true;
                r.port.persistentHome = true;
                yes(Dedicated.onVisible(observe(r, true)) == Dedicated.Action.NONE, "locked stays locked");
                yes(Dedicated.onVisible(observe(r, false)) == Dedicated.Action.NONE, "and no new lock is started");
            }
        });
        test("restore: partial restoration together with a journal write failure is reported as both and stays retryable", new TestMain.Body() {
            public void run() {
                Rig r = new Rig().withSession();
                r.act.hide(r.act.planHiding(Arrays.asList("com.example.a", "com.example.b"), java.util.Collections.<String>emptySet()));
                r.port.failUnhide.add("com.example.b");
                r.st.failWrites = true;
                Provisioning.Result res = r.act.restore();
                yes(!res.ok && res.partial, "not a success: " + res.reason);
                yes(res.reason.contains("restored [com.example.a]"), "names what was restored: " + res.reason);
                yes(res.reason.contains("com.example.b") && res.outstanding.contains("com.example.b"), "names what is still hidden: " + res.reason);
                yes(res.reason.contains("journal"), "reports the journal failure: " + res.reason);
                yes(!res.reason.startsWith("packages were restored"), "does not imply completeness");
                eq(Arrays.asList("com.example.a", "com.example.b"), PackagePolicy.journal(r.st), "journal entries are all kept");
                r.st.failWrites = false;
                r.port.failUnhide.clear();
                yes(r.act.restore().ok, "the retry completes");
                yes(PackagePolicy.journal(r.st).isEmpty() && r.port.hidden.isEmpty(), "journal and packages clean");
            }
        });
    }
}
