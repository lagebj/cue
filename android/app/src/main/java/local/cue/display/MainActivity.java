package local.cue.display;

import android.app.Activity;
import android.app.AlarmManager;
import android.app.PendingIntent;
import android.content.BroadcastReceiver;
import android.content.Context;
import android.content.Intent;
import android.content.IntentFilter;
import android.graphics.Color;
import android.graphics.Typeface;
import android.hardware.usb.UsbAccessory;
import android.hardware.usb.UsbManager;
import android.os.Bundle;
import android.os.Handler;
import android.os.Looper;
import android.os.ParcelFileDescriptor;
import android.os.Process;
import android.os.SystemClock;
import android.text.TextUtils;
import android.util.Log;
import android.util.TypedValue;
import android.view.Gravity;
import android.view.View;
import android.view.ViewGroup;
import android.view.WindowManager;
import android.widget.LinearLayout;
import android.widget.ProgressBar;
import android.widget.TextView;

import java.io.FileInputStream;
import java.io.IOException;
import java.util.ArrayList;
import java.util.List;
import java.util.concurrent.atomic.AtomicBoolean;

/**
 * The status screen for a 7 inch landscape display. It only reads: a USB accessory carries Cue's status from the
 * adapter to this device; nothing is ever sent back and no control exists on screen. All reading happens on a
 * background thread into one ordered state machine (Receiver); the UI thread only draws its latest view and re-judges freshness on a timer with
 * SystemClock.elapsedRealtime (never the appliance's clock).
 */
public class MainActivity extends Activity {
    private static final String ACTION_PERMISSION = "local.cue.display.USB_PERMISSION";
    private static final String MANUFACTURER = "Cue", MODEL = "Cue Display", VERSION = "1.0";
    private static final long TICK_MS = 250;

    private static final long PROCESS_START = SystemClock.elapsedRealtime();   // class load = process start
    private final Handler ui = new Handler(Looper.getMainLooper());
    /** Coalesces "the receiver has a newer view" into at most one posted refresh; never carries data or queues. */
    private final AtomicBoolean dirty = new AtomicBoolean();
    private final Receiver receiver = new Receiver(SystemClock.elapsedRealtime());
    private UsbManager usb;
    private ParcelFileDescriptor fd;       // the ONLY owner of the descriptor: closing it ends the reader's read
    private Thread reader;
    private ReaderWatchdog.Alive readerAlive;                          // asks whether {@link #reader} is still alive
    private final ReaderWatchdog watchdog = new ReaderWatchdog();      // a reader that outlives its close: see its class comment
    private boolean started;                                           // between onStart and onStop (the screen is ours)
    private boolean connected, permissionAsked;
    private String usbNote = "";
    private int ticks;
    private StatusLink.View view;
    private DedicatedController dedicated;                             // dedicated-device mode; everything optional, see Dedicated
    private final TapSequence taps = new TapSequence();                // the concealed first step of maintenance entry (the PIN is the second)

    private TextView headline, linkLine, nowTitle, nowName, position, engine, goLine, time, next, previous, footer, banner;
    private ProgressBar progress;
    private LinearLayout header, stateBox, tileRow;
    private final List<LinearLayout> tileCells = new ArrayList<LinearLayout>();
    private final List<TextView> issueRows = new ArrayList<TextView>();
    private LinearLayout issueBox;

    private final Runnable tick = new Runnable() {
        public void run() {
            view = receiver.evaluate(SystemClock.elapsedRealtime());
            ticks++;
            if (!connected && ticks % 8 == 0) {
                scanForAccessory();          // no broadcast needed to notice an accessory that appeared meanwhile
            }
            if (ticks % 8 == 4) {
                // startLockTask is refused ("Invalid task, not in foreground", seen at boot and behind the USB dialog on the
                // ZenPad) while another window is in front; retrying every two seconds also restores the lock after anything else
                dedicated.applyLock();
            }
            render();
            ui.postDelayed(this, TICK_MS);
        }
    };
    private final Runnable drain = new Runnable() {
        public void run() {
            dirty.set(false);                // before reading the view: an update arriving now posts another refresh
            view = receiver.view();
            render();
        }
    };
    private final Runnable lost = new Runnable() {
        public void run() {
            if (connected && !receiver.isOpen()) {
                closeAccessory();            // the current reader ended by itself: release the descriptor
            }
        }
    };

    private final Runnable stuckCheck = new Runnable() {
        public void run() {
            if (watchdog.overdue(SystemClock.elapsedRealtime())) {
                restartProcess();
            }
        }
    };

    private final BroadcastReceiver usbEvents = new BroadcastReceiver() {
        @Override
        public void onReceive(Context context, Intent intent) {
            String action = intent.getAction();
            if (UsbManager.ACTION_USB_ACCESSORY_DETACHED.equals(action)) {
                closeAccessory();
            } else if (ACTION_PERMISSION.equals(action)) {
                if (intent.getBooleanExtra(UsbManager.EXTRA_PERMISSION_GRANTED, false)) {
                    usbNote = "";
                    permissionAsked = false;
                    scanForAccessory();
                } else {
                    usbNote = "USB permission denied; unplug and replug, then allow";
                }
            } else if (UsbManager.ACTION_USB_ACCESSORY_ATTACHED.equals(action)) {
                permissionAsked = false;
                usbNote = "";
                scanForAccessory();
            }
        }
    };

    @Override
    protected void onCreate(Bundle state) {
        super.onCreate(state);
        usb = (UsbManager) getSystemService(Context.USB_SERVICE);
        getWindow().addFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON | WindowManager.LayoutParams.FLAG_FULLSCREEN);
        dedicated = new DedicatedController(this);
        dedicated.reconcile();
        if (Provisioning.enabled(dedicated.store)) {
            // dedicated operation only: show over a non-secure lock screen and wake the panel; an ordinary install does not
            getWindow().addFlags(WindowManager.LayoutParams.FLAG_SHOW_WHEN_LOCKED | WindowManager.LayoutParams.FLAG_DISMISS_KEYGUARD
                    | WindowManager.LayoutParams.FLAG_TURN_SCREEN_ON);
        }
        buildUi();
        header.setOnClickListener(new View.OnClickListener() {
            public void onClick(View v) {
                if (taps.tap(SystemClock.elapsedRealtime())) {
                    startActivity(new Intent(MainActivity.this, MaintenanceActivity.class));
                }
            }
        });
        view = receiver.evaluate(SystemClock.elapsedRealtime());
        render();
    }

    @Override
    protected void onStart() {
        super.onStart();
        started = true;
        IntentFilter f = new IntentFilter();
        f.addAction(UsbManager.ACTION_USB_ACCESSORY_DETACHED);
        f.addAction(UsbManager.ACTION_USB_ACCESSORY_ATTACHED);
        f.addAction(ACTION_PERMISSION);
        registerReceiver(usbEvents, f);
        scanForAccessory();
        ui.post(tick);
    }

    @Override
    protected void onResume() {
        super.onResume();
        dedicated.applyLock();            // enter or leave lock-task mode as Dedicated decides; never throws
    }

    @Override
    protected void onStop() {
        started = false;
        ui.removeCallbacks(tick);
        unregisterReceiver(usbEvents);
        closeAccessory();
        super.onStop();
    }

    @Override
    protected void onNewIntent(Intent intent) {
        super.onNewIntent(intent);
        setIntent(intent);
        scanForAccessory();
    }

    @Override
    public void onWindowFocusChanged(boolean hasFocus) {
        super.onWindowFocusChanged(hasFocus);
        if (hasFocus) {
            getWindow().getDecorView().setSystemUiVisibility(View.SYSTEM_UI_FLAG_HIDE_NAVIGATION | View.SYSTEM_UI_FLAG_FULLSCREEN
                    | View.SYSTEM_UI_FLAG_IMMERSIVE_STICKY | View.SYSTEM_UI_FLAG_LAYOUT_STABLE);
        }
    }

    // -- USB ----------------------------------------------------------------------------------------
    private void scanForAccessory() {
        if (connected) {
            return;
        }
        UsbAccessory[] list = usb.getAccessoryList();
        if (list == null) {
            return;
        }
        for (UsbAccessory a : list) {
            if (!MANUFACTURER.equals(a.getManufacturer()) || !MODEL.equals(a.getModel()) || !VERSION.equals(a.getVersion())) {
                continue;                       // somebody else's accessory: never opened
            }
            if (usb.hasPermission(a)) {
                open(a);
            } else if (!permissionAsked && Dedicated.mayRequestPermission(Provisioning.enabled(dedicated.store), SystemClock.elapsedRealtime() - PROCESS_START)) {
                permissionAsked = true;
                usb.requestPermission(a, PendingIntent.getBroadcast(this, 0, new Intent(ACTION_PERMISSION), 0));
            }
            return;
        }
    }

    private void open(UsbAccessory accessory) {
        closeAccessory();
        if (reader != null && reader.isAlive()) {
            usbNote = "previous USB reader still closing";   // bounded: never more than one old reader beside a new one
            return;
        }
        ParcelFileDescriptor p;
        try {
            p = usb.openAccessory(accessory);
        } catch (RuntimeException e) {
            p = null;
        }
        if (p == null) {
            return;
        }
        usbNote = "";
        fd = p;
        connected = true;
        final int gen = receiver.connect();
        final FileInputStream stream = new FileInputStream(p.getFileDescriptor());
        reader = new Thread(new Runnable() {
            public void run() {
                readLoop(gen, stream);
            }
        }, "cue-accessory-reader");
        reader.setDaemon(true);
        final Thread thread = reader;
        readerAlive = new ReaderWatchdog.Alive() {
            public boolean isAlive() {
                return thread.isAlive();
            }
        };
        reader.start();
    }

    /** Background thread: bytes in, state machine updated in arrival order. Never touches the UI. */
    private void readLoop(int gen, FileInputStream stream) {
        byte[] buf = new byte[16384];              // the accessory driver's maximum transfer
        try {
            while (true) {
                int n = stream.read(buf);
                if (n < 0) {
                    break;
                }
                if (receiver.onBytes(gen, buf, n, SystemClock.elapsedRealtime())) {
                    refresh();
                }
            }
        } catch (IOException e) {
            // the accessory went away or was closed
        }
        if (receiver.readerEnded(gen, SystemClock.elapsedRealtime())) {   // false when this reader was already obsolete
            refresh();
            ui.post(lost);
        }
    }

    private void refresh() {
        if (dirty.compareAndSet(false, true)) {
            ui.post(drain);
        }
    }

    private void closeAccessory() {
        receiver.end(SystemClock.elapsedRealtime());     // obsoletes the reader first: nothing it does can matter again
        if (fd != null) {
            try {
                fd.close();                              // closes the one descriptor; the blocked read then fails
            } catch (IOException ignored) {
                // nothing to do
            }
            fd = null;
        }
        if (reader != null) {
            reader.interrupt();                          // does not wake a read blocked in the kernel; the watchdog covers that
            watchdog.closing(readerAlive, SystemClock.elapsedRealtime());
            ui.postDelayed(stuckCheck, ReaderWatchdog.GRACE_MS + 100);
        }
        boolean was = connected;
        connected = false;
        if (was) {
            view = receiver.view();
            render();
        }
    }

    /**
     * The accessory reader could not be stopped (hardware defect D1): it is blocked in the kernel and keeps the accessory
     * device busy, so Android could never hand over the next accessory. Only ending the process frees it. The RestartGuard
     * decides, from the recent history only, whether to end the process now (and whether to schedule this app's own
     * relaunch: only while the screen was ours and never over a maintenance session) or to hold for a cooldown. Android may
     * still start the app itself (HOME, accessory attach); every such start is a fresh process with no reader.
     */
    private void restartProcess() {
        RestartGuard.Plan plan;
        try {
            plan = RestartGuard.plan(dedicated.store, SystemClock.elapsedRealtime(), started, dedicated.maintenanceActive());
        } catch (RuntimeException e) {
            plan = new RestartGuard.Plan(true, started, false);   // the recovery of PR 14 must never depend on the new bookkeeping
        }
        if (plan.held) {
            // too many recoveries in the last minute: stay up, say so on the screen, and look again shortly (not a loop of kills)
            Log.w("CueDisplay", "accessory reader still blocked; recovery held after repeated restarts");
            usbNote = "USB recovery paused after repeated restarts; retrying shortly";
            view = receiver.view();
            render();
            ui.postDelayed(stuckCheck, RestartGuard.HOLD_RETRY_MS);
            return;
        }
        Log.w("CueDisplay", "accessory reader still blocked after close; ending the process to release the accessory");
        if (plan.relaunch) {
            try {
                AlarmManager alarms = (AlarmManager) getSystemService(Context.ALARM_SERVICE);
                Intent again = new Intent(this, MainActivity.class).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK);
                alarms.set(AlarmManager.ELAPSED_REALTIME, SystemClock.elapsedRealtime() + 700,
                        PendingIntent.getActivity(this, 1, again, PendingIntent.FLAG_CANCEL_CURRENT));
            } catch (RuntimeException e) {
                Log.w("CueDisplay", "relaunch not scheduled: " + e);
            }
        }
        Process.killProcess(Process.myPid());
    }

    // -- screen -------------------------------------------------------------------------------------
    private TextView text(float sp, boolean bold) {
        TextView t = new TextView(this);
        t.setTextSize(TypedValue.COMPLEX_UNIT_DIP, sp);   // dip, not sp: a changed system font size must not push the layout around
        t.setMaxLines(1);
        t.setEllipsize(TextUtils.TruncateAt.END);
        t.setTextColor(Color.WHITE);
        if (bold) {
            t.setTypeface(Typeface.DEFAULT_BOLD);
        }
        return t;
    }

    private LinearLayout box(int orientation) {
        LinearLayout l = new LinearLayout(this);
        l.setOrientation(orientation);
        return l;
    }

    private static LinearLayout.LayoutParams weight(float w) {
        return new LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.MATCH_PARENT, w);
    }

    private void buildUi() {
        int pad = (int) (getResources().getDisplayMetrics().density * 12);
        LinearLayout root = box(LinearLayout.VERTICAL);
        root.setBackgroundColor(Color.BLACK);
        root.setPadding(pad, pad, pad, pad);

        header = box(LinearLayout.VERTICAL);
        header.setPadding(pad, pad / 2, pad, pad / 2);
        headline = text(48, true);
        linkLine = text(20, false);
        header.addView(headline);
        header.addView(linkLine);
        root.addView(header, new LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT));

        LinearLayout middle = box(LinearLayout.HORIZONTAL);
        stateBox = box(LinearLayout.VERTICAL);
        stateBox.setPadding(pad, pad, pad, 0);
        banner = text(22, true);
        nowTitle = text(22, false);
        nowName = text(38, true);
        nowName.setMaxLines(2);
        position = text(26, true);
        engine = text(22, false);
        progress = new ProgressBar(this, null, android.R.attr.progressBarStyleHorizontal);
        progress.setMax(1000);
        time = text(22, false);
        goLine = text(24, true);
        goLine.setMaxLines(2);
        for (View v : new View[] {banner, nowTitle, nowName, position, engine, progress, time, goLine}) {
            stateBox.addView(v);
        }
        LinearLayout right = box(LinearLayout.VERTICAL);
        right.setPadding(pad, pad, pad, 0);
        TextView nextTitle = text(22, false);
        nextTitle.setText("NEXT");
        next = text(32, true);
        next.setMaxLines(3);
        TextView prevTitle = text(18, false);
        prevTitle.setText("PREVIOUS");
        previous = text(20, false);
        previous.setMaxLines(2);
        for (View v : new View[] {nextTitle, next, prevTitle, previous}) {
            right.addView(v);
        }
        middle.addView(stateBox, weight(3));
        middle.addView(right, weight(2));
        root.addView(middle, new LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, 0, 1f));

        tileRow = box(LinearLayout.HORIZONTAL);
        for (int k = 0; k < 4; k++) {
            LinearLayout cell = box(LinearLayout.VERTICAL);
            cell.setPadding(pad / 2, pad / 3, pad / 2, pad / 3);
            TextView title = text(16, false), value = text(18, true), word = text(18, true);   // the word line is never clipped
            cell.addView(title);
            cell.addView(value);
            cell.addView(word);
            tileCells.add(cell);
            LinearLayout.LayoutParams lp = new LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f);
            lp.setMargins(pad / 4, pad / 3, pad / 4, pad / 3);
            tileRow.addView(cell, lp);
        }
        root.addView(tileRow, new LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT));
        issueBox = box(LinearLayout.VERTICAL);                    // fixed number of single-line rows: cannot grow with the warnings
        issueBox.setPadding(pad, 0, pad, 0);
        for (int k = 0; k < Presenter.MAX_ISSUE_LINES; k++) {
            TextView row = text(18, false);
            issueRows.add(row);
            issueBox.addView(row);
        }
        root.addView(issueBox, new LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT));
        footer = text(14, false);
        footer.setTextColor(Color.LTGRAY);
        footer.setPadding(pad, pad / 2, pad, 0);
        root.addView(footer, new LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT));
        setContentView(root);
    }

    private static int levelColor(String level, boolean current) {
        if (!current) {
            return Color.parseColor("#455A64");
        }
        return Readiness.READY.equals(level) ? Color.parseColor("#1B5E20")
                : Readiness.ATTENTION.equals(level) ? Color.parseColor("#E65100") : Color.parseColor("#B71C1C");
    }

    private void render() {
        Presenter.Screen s = Presenter.present(view, connected, usbNote);
        headline.setText(s.headline);
        linkLine.setText(s.linkLine);
        header.setBackgroundColor(levelColor(s.level, s.current));
        float dim = s.current ? 1f : 0.45f;
        stateBox.setAlpha(dim);
        banner.setText(s.hasState && !s.current ? "LAST KNOWN STATE - NOT CURRENT" : "");
        banner.setVisibility(banner.length() == 0 ? View.GONE : View.VISIBLE);
        nowTitle.setText(s.nowTitle);
        nowName.setText(s.nowName);
        position.setText(s.position);
        engine.setText(s.engine);
        progress.setVisibility(s.progress >= 0 ? View.VISIBLE : View.INVISIBLE);
        progress.setProgress(s.progress >= 0 ? (int) Math.round(s.progress * 1000) : 0);
        time.setText(s.time);
        goLine.setText(s.goLine);
        next.setText(s.next);
        previous.setText(s.previous);
        for (int k = 0; k < tileCells.size(); k++) {
            LinearLayout cell = tileCells.get(k);
            if (k < s.tiles.size()) {
                Presenter.Tile tile = s.tiles.get(k);
                ((TextView) cell.getChildAt(0)).setText(tile.title);
                ((TextView) cell.getChildAt(1)).setText(tile.value);
                ((TextView) cell.getChildAt(2)).setText("[" + tile.word() + "]");
                cell.setBackgroundColor(Color.parseColor("ok".equals(tile.state) ? "#1B5E20" : "warn".equals(tile.state) ? "#E65100"
                        : "bad".equals(tile.state) ? "#B71C1C" : "#37474F"));
            } else {
                for (int c = 0; c < 3; c++) {
                    ((TextView) cell.getChildAt(c)).setText("");
                }
                cell.setBackgroundColor(Color.parseColor("#212121"));
            }
        }
        List<String> lines = s.issueLines();
        for (int k = 0; k < issueRows.size(); k++) {
            issueRows.get(k).setText(k < lines.size() ? lines.get(k) : "");
        }
        footer.setText(s.footer);
    }
}
