package local.cue.display;

import android.app.Activity;
import android.app.ActivityManager;
import android.app.admin.DevicePolicyManager;
import android.content.ComponentName;
import android.content.Context;
import android.content.Intent;
import android.content.IntentFilter;
import android.content.pm.ApplicationInfo;
import android.content.pm.PackageManager;
import android.content.pm.ResolveInfo;
import android.hardware.usb.UsbManager;
import android.provider.Settings;
import android.view.inputmethod.InputMethodInfo;
import android.view.inputmethod.InputMethodManager;

import java.util.HashSet;
import java.util.List;
import java.util.Set;

/** PolicyPort over DevicePolicyManager, restricted to operations that exist on API 21. */
final class AndroidPolicy implements PolicyPort {
    private final Context context;
    private final Activity activity;               // for stopLockTask; null when only inspecting
    private final DevicePolicyManager dpm;
    private final PackageManager pm;
    private final ComponentName admin, home;

    AndroidPolicy(Context context, Activity activity) {
        this.context = context;
        this.activity = activity;
        dpm = (DevicePolicyManager) context.getSystemService(Context.DEVICE_POLICY_SERVICE);
        pm = context.getPackageManager();
        admin = new ComponentName(context, DeviceAdmin.class);
        home = new ComponentName(context, "local.cue.display.Home");
    }

    public boolean isDeviceOwner() {
        return dpm.isDeviceOwnerApp(context.getPackageName());
    }

    public boolean isLockTaskPermitted() {
        return dpm.isLockTaskPermitted(context.getPackageName());
    }

    public void setLockTaskAuthorized(boolean on) {
        try {
            dpm.setLockTaskPackages(admin, on ? Dedicated.lockTaskPackages(context.getPackageName()) : new String[0]);
        } catch (SecurityException e) {
            throw new PolicyException("lock-task list refused: " + e.getMessage(), e);
        }
    }

    public boolean isPersistentHome() {
        return pm.getComponentEnabledSetting(home) == PackageManager.COMPONENT_ENABLED_STATE_ENABLED;
    }

    public void setPersistentHome(boolean on) {
        try {
            if (on) {
                dpm.clearPackagePersistentPreferredActivities(admin, context.getPackageName());   // never a duplicate registration
                pm.setComponentEnabledSetting(home, PackageManager.COMPONENT_ENABLED_STATE_ENABLED, PackageManager.DONT_KILL_APP);
                IntentFilter filter = new IntentFilter(Intent.ACTION_MAIN);
                filter.addCategory(Intent.CATEGORY_HOME);
                filter.addCategory(Intent.CATEGORY_DEFAULT);
                dpm.addPersistentPreferredActivity(admin, filter, home);
            } else {
                dpm.clearPackagePersistentPreferredActivities(admin, context.getPackageName());
                pm.setComponentEnabledSetting(home, PackageManager.COMPONENT_ENABLED_STATE_DISABLED, PackageManager.DONT_KILL_APP);
            }
        } catch (SecurityException e) {
            throw new PolicyException("home activity refused: " + e.getMessage(), e);
        }
    }

    public boolean isHidden(String pkg) {
        try {
            return dpm.isApplicationHidden(admin, pkg);
        } catch (SecurityException e) {
            throw new PolicyException("cannot read hidden state of " + pkg + ": " + e.getMessage(), e);
        }
    }

    public void setHidden(String pkg, boolean hidden) {
        boolean done;
        try {
            done = dpm.setApplicationHidden(admin, pkg, hidden);
        } catch (SecurityException e) {
            throw new PolicyException("hiding " + pkg + " refused: " + e.getMessage(), e);
        }
        if (!done || dpm.isApplicationHidden(admin, pkg) != hidden) {
            throw new PolicyException("Android did not " + (hidden ? "hide " : "unhide ") + pkg);
        }
    }

    @SuppressWarnings("deprecation")
    public Set<String> installedPackages() {
        Set<String> out = new HashSet<String>();
        // GET_UNINSTALLED_PACKAGES also lists packages that are currently hidden, which is what restoring needs
        for (ApplicationInfo info : pm.getInstalledApplications(PackageManager.GET_UNINSTALLED_PACKAGES)) {
            out.add(info.packageName);
        }
        return out;
    }

    public boolean isInLockTask() {
        return ((ActivityManager) context.getSystemService(Context.ACTIVITY_SERVICE)).isInLockTaskMode();
    }

    public void leaveLockTask() {
        if (activity == null) {
            return;
        }
        try {
            activity.stopLockTask();
        } catch (IllegalStateException maybeNotLocked) {
            // not proof that the session ended: the state is asked for below
        }
        if (isInLockTask()) {
            throw new PolicyException("Android still reports lock-task mode after stopLockTask");
        }
    }

    public void relinquishOwner() {
        try {
            dpm.clearDeviceOwnerApp(context.getPackageName());
        } catch (SecurityException e) {
            throw new PolicyException("clearing device owner refused: " + e.getMessage(), e);
        }
        try {
            dpm.removeActiveAdmin(admin);
        } catch (RuntimeException e) {
            // the admin may already be gone together with the ownership; the caller verifies isDeviceOwner()
        }
    }

    /** Packages that fill a role the device or its maintenance needs: refused for hiding whatever the allowlist says. */
    Set<String> roleProtected() {
        Set<String> out = new HashSet<String>();
        Intent homeIntent = new Intent(Intent.ACTION_MAIN).addCategory(Intent.CATEGORY_HOME);
        Intent settings = new Intent(Settings.ACTION_SETTINGS);
        Intent dev = new Intent(Settings.ACTION_APPLICATION_DEVELOPMENT_SETTINGS);
        Intent installer = new Intent(Intent.ACTION_VIEW).setType("application/vnd.android.package-archive");
        Intent usb = new Intent(UsbManager.ACTION_USB_ACCESSORY_ATTACHED);
        Intent main = new Intent(Intent.ACTION_MAIN).addCategory(Intent.CATEGORY_LAUNCHER);
        for (Intent i : new Intent[] {homeIntent, settings, dev, installer, usb}) {
            List<ResolveInfo> list = pm.queryIntentActivities(i, PackageManager.MATCH_DEFAULT_ONLY);
            for (ResolveInfo r : list) {
                out.add(r.activityInfo.packageName);
            }
        }
        for (ResolveInfo r : pm.queryIntentActivities(main, 0)) {
            if (r.activityInfo.packageName.equals(context.getPackageName())) {
                out.add(r.activityInfo.packageName);
            }
        }
        InputMethodManager imm = (InputMethodManager) context.getSystemService(Context.INPUT_METHOD_SERVICE);
        for (InputMethodInfo m : imm.getInputMethodList()) {
            out.add(m.getPackageName());
        }
        ResolveInfo defaultHome = pm.resolveActivity(homeIntent, PackageManager.MATCH_DEFAULT_ONLY);
        if (defaultHome != null) {
            out.add(defaultHome.activityInfo.packageName);
        }
        return out;
    }
}
