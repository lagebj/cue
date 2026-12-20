package local.cue.display;

import java.util.Set;

/**
 * The device-owner operations Cue Display uses, all available on API 21. It is the only seam between the decisions in this
 * package (tested on the JVM with a fake) and Android's DevicePolicyManager (AndroidPolicy). Nothing here can reach Cue
 * Core, play audio or open a network connection. Every mutator is followed by a query in the callers, because a call that
 * returns normally is not proof that the policy changed.
 */
interface PolicyPort {
    boolean isDeviceOwner();

    /** Whether Android would let this package pin itself (DevicePolicyManager.isLockTaskPermitted). */
    boolean isLockTaskPermitted();

    /** Adds or removes this package (and the one system package it needs) from the lock-task allowlist. */
    void setLockTaskAuthorized(boolean on);

    /** True when the HOME trampoline component is enabled. Android does not expose the persistent-preferred registration itself. */
    boolean isPersistentHome();

    /** Makes this app the persistent HOME activity (and enables its HOME trampoline), or undoes both. */
    void setPersistentHome(boolean on);

    boolean isHidden(String pkg);

    void setHidden(String pkg, boolean hidden);

    Set<String> installedPackages();

    /** Whether this app's task is in lock-task mode right now (ActivityManager.isInLockTaskMode). */
    boolean isInLockTask();

    /** Asks to end this app's own lock-task session; API 21 does not end it when the package leaves the allowlist. */
    void leaveLockTask();

    /** Gives up device ownership. Only after every other policy has been restored. */
    void relinquishOwner();
}
