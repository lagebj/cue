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
import android.view.ViewGroup;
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
 */
public class MaintenanceActivity extends Activity {
    private DedicatedController ctl;
    private final Handler ui = new Handler(Looper.getMainLooper());
    private LinearLayout root;
    private TextView status;
    private String message = "";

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
        status.setText("Choose " + Maintenance.MIN_PIN + " to " + Maintenance.MAX_PIN + " digits. It is stored only on this device, as a salted hash, and it is the "
                + "only way back into Android from the dedicated display. There is no default PIN and no reset: if it is lost, "
                + "recovery needs USB debugging (docs/DISPLAY-PROVISIONING.md). " + message);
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
                Maintenance.PinResult r = ctl.maintenance.setPin(first, DedicatedController.now());
                message = r == Maintenance.PinResult.OK ? (change ? "PIN changed." : "PIN saved. Now enter it once to test the maintenance entry.")
                        : r == Maintenance.PinResult.TOO_SHORT ? "Too short." : r == Maintenance.PinResult.NOT_DIGITS ? "Digits only." : "Not authorised.";
                show();
            }
        }));
        root.addView(button("Back", new View.OnClickListener() {
            public void onClick(View v) {
                finish();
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
                message = o == Maintenance.Outcome.OK ? "" : o == Maintenance.Outcome.LOCKED ? "Locked out for a while." : "Wrong PIN.";
                if (o == Maintenance.Outcome.OK) {
                    ctl.applyLock();                         // maintenance wins: leaves lock-task mode if it was on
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
        return "Device owner: " + (s.deviceOwner ? "yes" : "no") + "\nDedicated mode: " + (s.enabled ? "ENABLED" : "off")
                + "\nLock-task permitted: " + (s.lockTaskPermitted ? "yes" : "no") + "\nIn lock-task now: " + (s.inLockTask ? "yes" : "no")
                + "\nPackages hidden by Cue: " + hidden.size() + "\nMaintenance session left: "
                + (ctl.maintenance.remainingMs(now) / 60000 + 1) + " min\n" + message;
    }

    private void showMenu() {
        reset("Maintenance (authorised)");
        status.setText(describe());
        root.addView(button("Open Android settings", new View.OnClickListener() {
            public void onClick(View v) {
                startActivity(new Intent(Settings.ACTION_SETTINGS));
            }
        }));
        root.addView(button("Developer options (USB debugging)", new View.OnClickListener() {
            public void onClick(View v) {
                startActivity(new Intent(Settings.ACTION_APPLICATION_DEVELOPMENT_SETTINGS));
            }
        }));
        root.addView(button(Provisioning.enabled(ctl.store) ? "Disable dedicated mode" : "Enable dedicated mode", new View.OnClickListener() {
            public void onClick(View v) {
                Provisioning.Result r = Provisioning.enabled(ctl.store) ? Provisioning.disable(ctl.policy, ctl.store)
                        : Provisioning.enable(ctl.policy, ctl.maintenance, ctl.store, DedicatedController.now());
                message = r.reason;
                show();
            }
        }));
        root.addView(button("Hide listed packages (next batch)", new View.OnClickListener() {
            public void onClick(View v) {
                confirmHide();
            }
        }));
        root.addView(button("Restore hidden packages", new View.OnClickListener() {
            public void onClick(View v) {
                message = PackagePolicy.restoreAll(ctl.policy, ctl.store).reason;
                show();
            }
        }));
        root.addView(button("Change maintenance PIN", new View.OnClickListener() {
            public void onClick(View v) {
                showSetPin(true);
            }
        }));
        root.addView(button("End maintenance and return to Cue", new View.OnClickListener() {
            public void onClick(View v) {
                ctl.maintenance.end();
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

    private String readAllowlistText() {
        try {
            InputStream in = getAssets().open("hide-allowlist.txt");
            try {
                ByteArrayOutputStream out = new ByteArrayOutputStream();
                byte[] buf = new byte[4096];
                int n;
                while ((n = in.read(buf)) > 0) {
                    out.write(buf, 0, n);
                }
                return out.toString("UTF-8");
            } finally {
                in.close();
            }
        } catch (IOException e) {
            return "";
        }
    }

    private void confirmHide() {
        List<String> problems = new ArrayList<String>();
        List<String> allow = PackagePolicy.parseAllowlist(readAllowlistText(), problems);
        if (!problems.isEmpty()) {
            message = "Allowlist invalid, nothing hidden: " + problems;
            show();
            return;
        }
        final PackagePolicy.Plan plan = PackagePolicy.plan(allow, ctl.policy, ctl.policy.roleProtected());
        new AlertDialog.Builder(this).setTitle("Hide these packages?").setMessage(plan.summary())
                .setNegativeButton("Cancel", null)
                .setPositiveButton("Hide", new DialogInterface.OnClickListener() {
                    public void onClick(DialogInterface d, int which) {
                        message = PackagePolicy.apply(plan, ctl.policy, ctl.store).reason;
                        show();
                    }
                }).show();
    }

    private void confirmDeprovision() {
        new AlertDialog.Builder(this).setTitle("Remove device owner?")
                .setMessage("Restores hidden packages, removes the kiosk, the HOME setting and the lock-task permission, then gives up device ownership. "
                        + "Cue Display keeps working as an ordinary app. If any step fails, ownership is kept.")
                .setNegativeButton("Cancel", null)
                .setPositiveButton("Remove", new DialogInterface.OnClickListener() {
                    public void onClick(DialogInterface d, int which) {
                        message = Provisioning.deprovision(ctl.policy, ctl.store).reason;
                        show();
                    }
                }).show();
    }
}
