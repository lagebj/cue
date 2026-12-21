package local.cue.display;

import android.app.Activity;
import android.app.AlertDialog;
import android.content.DialogInterface;
import android.content.Intent;
import android.graphics.Color;
import android.os.Bundle;
import android.os.Handler;
import android.os.Looper;
import android.provider.Settings;
import android.text.InputType;
import android.util.TypedValue;
import android.view.View;
import android.view.WindowManager;
import android.widget.Button;
import android.widget.EditText;
import android.widget.LinearLayout;
import android.widget.ScrollView;
import android.widget.TextView;

import java.io.ByteArrayOutputStream;
import java.io.IOException;
import java.io.InputStream;
import java.util.ArrayList;
import java.util.List;

/**
 * Local maintenance: set or enter the maintenance PIN, then (inside an authorised, time-limited session) leave the kiosk,
 * reach Android settings, inspect and change the dedicated-device policies, hide or restore packages, return to Cue or
 * remove device ownership. Nothing here talks to Cue Core and nothing is reachable without the PIN. It needs no network,
 * no ADB and no host.
 *
 * The screen only presents; every privileged action goes through {@link MaintenanceActions}, which re-checks the session
 * when the action runs, so a button or confirmation dialog left open past expiry does nothing. At expiry the menu and any
 * open confirmation are withdrawn and a one-shot alarm brings Cue Display forward (see DedicatedController).
 */
public class MaintenanceActivity extends Activity {
    private DedicatedController ctl;
    private final Handler ui = new Handler(Looper.getMainLooper());
    private LinearLayout root;
    private TextView status;
    private String message = "";
    private AlertDialog dialog;

    private final Runnable expired = new Runnable() {
        public void run() {
            message = "Maintenance session expired.";
            show();
        }
    };

    @Override
    protected void onCreate(Bundle state) {
        super.onCreate(state);
        getWindow().addFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON);
        ctl = new DedicatedController(this);
        show();
    }

    @Override
    protected void onResume() {
        super.onResume();
        show();
    }

    @Override
    protected void onDestroy() {
        ui.removeCallbacks(expired);
        closeDialog();
        super.onDestroy();
    }

    private void closeDialog() {
        if (dialog != null) {
            dialog.dismiss();
            dialog = null;
        }
    }

    private TextView text(String s, float dip, boolean bold) {
        TextView t = new TextView(this);
        t.setText(s);
        t.setTextSize(TypedValue.COMPLEX_UNIT_DIP, dip);
        t.setTextColor(Color.WHITE);
        if (bold) {
            t.setTypeface(android.graphics.Typeface.DEFAULT_BOLD);
        }
        return t;
    }

    private Button button(String label, View.OnClickListener l) {
        Button b = new Button(this);
        b.setText(label);
        b.setOnClickListener(l);
        return b;
    }

    private void reset(String title) {
        int pad = (int) (getResources().getDisplayMetrics().density * 16);
        closeDialog();                                   // a confirmation never outlives the screen it belongs to
        ui.removeCallbacks(expired);
        root = new LinearLayout(this);
        root.setOrientation(LinearLayout.VERTICAL);
        root.setBackgroundColor(Color.BLACK);
        root.setPadding(pad, pad, pad, pad);
        root.addView(text(title, 28, true));
        status = text("", 16, false);
        root.addView(status);
        ScrollView sv = new ScrollView(this);
        sv.addView(root);
        setContentView(sv);
    }

    private void show() {
        long now = DedicatedController.now();
        if (!ctl.maintenance.configured()) {
            showSetPin(false);
        } else if (!ctl.maintenance.active(now)) {
            showEnterPin();
        } else {
            showMenu();
        }
    }

    /** Runs a privileged action: its result is shown, and the screen is rebuilt from the real state afterwards. */
    private void report(Provisioning.Result r) {
        message = (r.ok ? "" : "FAILED: ") + r.reason;
        show();
    }

    // -- PIN -----------------------------------------------------------------------------------------------------------
    private EditText pinField(String hint) {
        EditText e = new EditText(this);
        e.setHint(hint);
        e.setInputType(InputType.TYPE_CLASS_NUMBER | InputType.TYPE_NUMBER_VARIATION_PASSWORD);
        e.setTextColor(Color.WHITE);
        e.setHintTextColor(Color.GRAY);
        return e;
    }

    private void showSetPin(final boolean change) {
        reset(change ? "Change the maintenance PIN" : "Set a maintenance PIN");
        status.setText((ctl.maintenance.wasResetByRecovery() ? "The PIN was cleared over ADB. Choose a new one now. " : "")
                + "Choose " + Maintenance.MIN_PIN + " to " + Maintenance.MAX_PIN + " digits. It is stored only on this device, as a salted hash, and it is the "
                + "only way back into Android from the dedicated display. There is no default PIN. If it is lost, recovery needs USB debugging "
                + "(docs/DISPLAY-PROVISIONING.md), otherwise a factory reset. " + message);
        final EditText a = pinField("New PIN"), b = pinField("Repeat the PIN");
        root.addView(a);
        root.addView(b);
        root.addView(button("Save PIN", new View.OnClickListener() {
            public void onClick(View v) {
                String first = a.getText().toString();
                if (!first.equals(b.getText().toString())) {
                    message = "The two entries differ.";
                    showSetPin(change);
                    return;
                }
                if (change) {
                    Provisioning.Result r = ctl.actions.changePin(first);   // re-checks the session now
                    message = r.reason;
                    show();
                    return;
                }
                Maintenance.PinResult r = ctl.maintenance.setPin(first, DedicatedController.now());
                RecoveryReceiver.close(MaintenanceActivity.this);
                message = r == Maintenance.PinResult.OK ? "PIN saved. Now enter it once to test the maintenance entry."
                        : r == Maintenance.PinResult.TOO_SHORT ? "Too short." : r == Maintenance.PinResult.NOT_DIGITS ? "Digits only."
                        : r == Maintenance.PinResult.STORAGE_ERROR ? "The PIN could NOT be saved (storage error); nothing was set." : "Not authorised.";
                show();
            }
        }));
        root.addView(button("Back", new View.OnClickListener() {
            public void onClick(View v) {
                if (change) {
                    show();
                } else {
                    finish();
                }
            }
        }));
    }

    private void showEnterPin() {
        reset("Maintenance");
        long now = DedicatedController.now();
        long locked = ctl.maintenance.lockedUntil(now);
        status.setText(locked > 0 ? "Too many wrong PINs. Try again in " + ((locked - now) / 1000 + 1) + " s." : "Enter the maintenance PIN. " + message);
        final EditText pin = pinField("PIN");
        root.addView(pin);
        root.addView(button("Enter", new View.OnClickListener() {
            public void onClick(View v) {
                Maintenance.Outcome o = ctl.maintenance.authorize(pin.getText().toString(), DedicatedController.now());
                message = o == Maintenance.Outcome.OK ? "" : o == Maintenance.Outcome.LOCKED ? "Locked out for a while."
                        : o == Maintenance.Outcome.STORAGE_ERROR ? "Could not save the session (storage error): not authorised." : "Wrong PIN.";
                if (o == Maintenance.Outcome.OK) {
                    RecoveryReceiver.close(MaintenanceActivity.this);   // a working PIN means no recovery window is needed
                    ctl.applyLock();                         // maintenance wins: leaves lock-task mode if it was on
                    ctl.scheduleExpiryReturn();              // and Cue Display is brought back once when the session ends
                }
                show();
            }
        }));
        root.addView(button("Back to Cue", new View.OnClickListener() {
            public void onClick(View v) {
                finish();
            }
        }));
        if (locked > 0) {
            ui.postDelayed(new Runnable() {
                public void run() {
                    if (!isFinishing()) {
                        show();
                    }
                }
            }, 1000);
        }
    }

    // -- menu ----------------------------------------------------------------------------------------------------------
    private String describe() {
        long now = DedicatedController.now();
        Dedicated.State s = ctl.state();
        List<String> hidden = PackagePolicy.journal(ctl.store);
        String last = Provisioning.lastReconcile(ctl.store);
        return "Device owner: " + (s.deviceOwner ? "yes" : "no") + "\n" + Dedicated.describe(s) + "\nLock-task permitted: " + (s.lockTaskPermitted ? "yes" : "no")
                + "   In lock-task now: " + (s.inLockTask ? "yes" : "no") + "\nLast policy reconcile: " + (last == null ? "not recorded" : last)
                + "\nPackages hidden by Cue (journal): " + hidden.size() + "\nMaintenance session left: "
                + (ctl.maintenance.remainingMs(now) / 60000 + 1) + " min\n" + message;
    }

    private void showMenu() {
        reset("Maintenance (authorised)");
        status.setText(describe());
        long left = ctl.maintenance.remainingMs(DedicatedController.now());
        ui.postDelayed(expired, left + 200);              // withdraw this screen and any confirmation at expiry
        root.addView(button("Open Android settings", new View.OnClickListener() {
            public void onClick(View v) {
                openExternal(new Intent(Settings.ACTION_SETTINGS));
            }
        }));
        root.addView(button("Developer options (USB debugging)", new View.OnClickListener() {
            public void onClick(View v) {
                openExternal(new Intent(Settings.ACTION_APPLICATION_DEVELOPMENT_SETTINGS));
            }
        }));
        root.addView(button(Provisioning.enabled(ctl.store) ? "Disable dedicated mode" : "Enable dedicated mode", new View.OnClickListener() {
            public void onClick(View v) {
                report(Provisioning.enabled(ctl.store) ? ctl.actions.disableDedicated() : ctl.actions.enableDedicated());
            }
        }));
        root.addView(button("Hide listed packages (next batch)", new View.OnClickListener() {
            public void onClick(View v) {
                confirmHide();
            }
        }));
        root.addView(button("Restore hidden packages", new View.OnClickListener() {
            public void onClick(View v) {
                report(ctl.actions.restore());
            }
        }));
        root.addView(button("Restore all LISTED packages (if the journal was lost)", new View.OnClickListener() {
            public void onClick(View v) {
                report(ctl.actions.restoreListed(allowlist(new ArrayList<String>())));
            }
        }));
        root.addView(button("Change maintenance PIN", new View.OnClickListener() {
            public void onClick(View v) {
                if (ctl.actions.gate().ok) {
                    showSetPin(true);
                } else {
                    report(ctl.actions.gate());
                }
            }
        }));
        root.addView(button("End maintenance and return to Cue", new View.OnClickListener() {
            public void onClick(View v) {
                Provisioning.Result r = ctl.actions.endSession();
                if (!r.ok) {
                    report(r);
                    return;
                }
                ctl.cancelExpiryReturn();
                startActivity(new Intent(MaintenanceActivity.this, MainActivity.class).addFlags(Intent.FLAG_ACTIVITY_CLEAR_TOP | Intent.FLAG_ACTIVITY_NEW_TASK));
                finish();
            }
        }));
        root.addView(button("Remove all policies and device owner...", new View.OnClickListener() {
            public void onClick(View v) {
                confirmDeprovision();
            }
        }));
    }

    /** Android Settings cannot be gated once open; the gate is checked now and the expiry alarm brings Cue back later. */
    private void openExternal(Intent intent) {
        Provisioning.Result g = ctl.actions.mayOpenExternal();
        if (!g.ok) {
            report(g);
            return;
        }
        startActivity(intent);
    }

    private List<String> allowlist(List<String> problems) {
        try {
            InputStream in = getAssets().open("hide-allowlist.txt");
            try {
                ByteArrayOutputStream out = new ByteArrayOutputStream();
                byte[] buf = new byte[4096];
                int n;
                while ((n = in.read(buf)) > 0) {
                    out.write(buf, 0, n);
                }
                return PackagePolicy.parseAllowlist(out.toString("UTF-8"), problems);
            } finally {
                in.close();
            }
        } catch (IOException e) {
            problems.add("allowlist unreadable");
            return new ArrayList<String>();
        }
    }

    private void confirmHide() {
        List<String> problems = new ArrayList<String>();
        List<String> allow = allowlist(problems);
        if (!problems.isEmpty()) {
            message = "Allowlist invalid, nothing hidden: " + problems;
            show();
            return;
        }
        final PackagePolicy.Plan plan = ctl.actions.planHiding(allow, ctl.policy.roleProtected());
        dialog = new AlertDialog.Builder(this).setTitle("Hide these packages?").setMessage(plan.summary())
                .setNegativeButton("Cancel", null)
                .setPositiveButton("Hide", new DialogInterface.OnClickListener() {
                    public void onClick(DialogInterface d, int which) {
                        report(ctl.actions.hide(plan));        // re-checks the session now, not when the dialog was opened
                    }
                }).show();
    }

    private void confirmDeprovision() {
        dialog = new AlertDialog.Builder(this).setTitle("Remove device owner?")
                .setMessage("Restores hidden packages, removes the kiosk, the HOME setting and the lock-task permission, then gives up device ownership. "
                        + "Cue Display keeps working as an ordinary app. If any step fails, ownership is kept.")
                .setNegativeButton("Cancel", null)
                .setPositiveButton("Remove", new DialogInterface.OnClickListener() {
                    public void onClick(DialogInterface d, int which) {
                        report(ctl.actions.deprovision());     // re-checks the session now
                    }
                }).show();
    }
}
