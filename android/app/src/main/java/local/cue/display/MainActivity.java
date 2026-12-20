package local.cue.display;

import android.app.Activity;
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
import android.os.SystemClock;
import android.text.TextUtils;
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
import java.util.concurrent.atomic.AtomicReference;

/**
 * The status screen for a 7 inch landscape display. It only reads: a USB accessory carries Cue's status from the
 * adapter to this device; nothing is ever sent back and no control exists on screen. All reading happens on a
 * background thread; the UI thread only applies the newest received event and re-judges freshness on a timer with
 * SystemClock.elapsedRealtime (never the appliance's clock).
 */
public class MainActivity extends Activity {
    private static final String ACTION_PERMISSION = "local.cue.display.USB_PERMISSION";
    private static final String MANUFACTURER = "Cue", MODEL = "Cue Display", VERSION = "1.0";
    private static final long TICK_MS = 250;

    private final Handler ui = new Handler(Looper.getMainLooper());
    private final AtomicReference<Pending> pending = new AtomicReference<Pending>();
    /** The newest event from the reader thread of one connection (generation); only the newest is kept. */
    private static final class Pending {
        final int generation;
        final Inbox.Event event;

        Pending(int generation, Inbox.Event event) {
            this.generation = generation;
            this.event = event;
        }
    }

    private final StatusLink link = new StatusLink();
    private UsbManager usb;
    private ParcelFileDescriptor fd;
    private FileInputStream in;
    private Thread reader;
    private int generation;
    private boolean connected, permissionAsked;
    private String usbNote = "";
    private int ticks;
    private StatusLink.View view;

    private TextView headline, linkLine, nowTitle, nowName, position, engine, goLine, time, next, previous, issues, footer, banner;
    private ProgressBar progress;
    private LinearLayout header, stateBox, tileRow;
    private final List<TextView> tileViews = new ArrayList<TextView>();

    private final Runnable tick = new Runnable() {
        public void run() {
            view = link.evaluate(SystemClock.elapsedRealtime());
            if (!connected && ++ticks % 8 == 0) {
                scanForAccessory();          // no broadcast needed to notice an accessory that appeared meanwhile
            }
            render();
            ui.postDelayed(this, TICK_MS);
        }
    };
    private final Runnable drain = new Runnable() {
        public void run() {
            Pending p = pending.getAndSet(null);
            if (p == null || p.generation != generation) {
                return;
            }
            if (p.event.disconnected) {
                closeAccessory();            // releases the descriptor; the periodic scan reconnects
                return;
            }
            view = p.event.applyTo(link);
            render();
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
        buildUi();
        view = link.evaluate(SystemClock.elapsedRealtime());
        render();
    }

    @Override
    protected void onStart() {
        super.onStart();
        IntentFilter f = new IntentFilter();
        f.addAction(UsbManager.ACTION_USB_ACCESSORY_DETACHED);
        f.addAction(UsbManager.ACTION_USB_ACCESSORY_ATTACHED);
        f.addAction(ACTION_PERMISSION);
        registerReceiver(usbEvents, f);
        scanForAccessory();
        ui.post(tick);
    }

    @Override
    protected void onStop() {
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
            } else if (!permissionAsked) {
                permissionAsked = true;
                usb.requestPermission(a, PendingIntent.getBroadcast(this, 0, new Intent(ACTION_PERMISSION), 0));
            }
            return;
        }
    }

    private void open(UsbAccessory accessory) {
        closeAccessory();
        ParcelFileDescriptor p;
        try {
            p = usb.openAccessory(accessory);
        } catch (RuntimeException e) {
            p = null;
        }
        if (p == null) {
            return;
        }
        fd = p;
        in = new FileInputStream(p.getFileDescriptor());
        connected = true;
        final int gen = ++generation;
        final FileInputStream stream = in;
        reader = new Thread(new Runnable() {
            public void run() {
                readLoop(gen, stream);
            }
        }, "cue-accessory-reader");
        reader.setDaemon(true);
        reader.start();
    }

    /** Background thread: bytes in, frames out. Never touches the UI; hands over only the newest event. */
    private void readLoop(int gen, FileInputStream stream) {
        Inbox inbox = new Inbox();                 // parsing state is private to this connection
        byte[] buf = new byte[16384];              // the accessory driver's maximum transfer
        try {
            while (true) {
                int n = stream.read(buf);
                if (n < 0) {
                    break;
                }
                Inbox.Event e = inbox.onBytes(buf, n, SystemClock.elapsedRealtime());
                if (e != null) {
                    hand(gen, e);
                }
            }
        } catch (IOException e) {
            // the accessory went away or was closed
        }
        hand(gen, Inbox.disconnected(SystemClock.elapsedRealtime()));
    }

    private void hand(int gen, Inbox.Event e) {
        if (pending.getAndSet(new Pending(gen, e)) == null) {
            ui.post(drain);
        }
    }

    private void closeAccessory() {
        generation++;                              // anything the old reader still hands over is ignored
        if (in != null) {
            try {
                in.close();
            } catch (IOException ignored) {
                // nothing to do
            }
            in = null;
        }
        if (fd != null) {
            try {
                fd.close();
            } catch (IOException ignored) {
                // nothing to do
            }
            fd = null;
        }
        boolean was = connected;
        connected = false;
        pending.set(null);
        if (was) {
            view = link.disconnected(SystemClock.elapsedRealtime());   // nothing received before is current any more
            render();
        }
    }

    // -- screen -------------------------------------------------------------------------------------
    private TextView text(float sp, boolean bold) {
        TextView t = new TextView(this);
        t.setTextSize(sp);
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
        headline = text(52, true);
        linkLine = text(20, false);
        header.addView(headline);
        header.addView(linkLine);
        root.addView(header, new LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT));

        LinearLayout middle = box(LinearLayout.HORIZONTAL);
        stateBox = box(LinearLayout.VERTICAL);
        stateBox.setPadding(pad, pad, pad, 0);
        banner = text(22, true);
        nowTitle = text(22, false);
        nowName = text(44, true);
        nowName.setMaxLines(2);
        nowName.setEllipsize(TextUtils.TruncateAt.END);
        position = text(28, true);
        engine = text(26, false);
        progress = new ProgressBar(this, null, android.R.attr.progressBarStyleHorizontal);
        progress.setMax(1000);
        time = text(24, false);
        goLine = text(26, true);
        for (View v : new View[] {banner, nowTitle, nowName, position, engine, progress, time, goLine}) {
            stateBox.addView(v);
        }
        LinearLayout right = box(LinearLayout.VERTICAL);
        right.setPadding(pad, pad, pad, 0);
        TextView nextTitle = text(22, false);
        nextTitle.setText("NEXT");
        next = text(34, true);
        next.setMaxLines(3);
        next.setEllipsize(TextUtils.TruncateAt.END);
        TextView prevTitle = text(18, false);
        prevTitle.setText("PREVIOUS");
        previous = text(22, false);
        previous.setMaxLines(2);
        previous.setEllipsize(TextUtils.TruncateAt.END);
        for (View v : new View[] {nextTitle, next, prevTitle, previous}) {
            right.addView(v);
        }
        middle.addView(stateBox, weight(3));
        middle.addView(right, weight(2));
        root.addView(middle, new LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, 0, 1f));

        tileRow = box(LinearLayout.HORIZONTAL);
        for (int k = 0; k < 4; k++) {
            TextView t = text(20, true);
            t.setPadding(pad, pad / 2, pad, pad / 2);
            t.setGravity(Gravity.LEFT);
            tileViews.add(t);
            LinearLayout.LayoutParams lp = new LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f);
            lp.setMargins(pad / 4, pad / 2, pad / 4, pad / 2);
            tileRow.addView(t, lp);
        }
        root.addView(tileRow, new LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT));
        issues = text(22, false);
        issues.setPadding(pad, 0, pad, 0);
        root.addView(issues, new LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT));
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
        for (int k = 0; k < tileViews.size(); k++) {
            TextView t = tileViews.get(k);
            if (k < s.tiles.size()) {
                Presenter.Tile tile = s.tiles.get(k);
                t.setText(tile.title + "\n" + tile.value + "\n[" + tile.word() + "]");
                t.setBackgroundColor(Color.parseColor("ok".equals(tile.state) ? "#1B5E20" : "warn".equals(tile.state) ? "#E65100"
                        : "bad".equals(tile.state) ? "#B71C1C" : "#37474F"));
                t.setVisibility(View.VISIBLE);
            } else {
                t.setText("");
                t.setBackgroundColor(Color.parseColor("#212121"));
            }
        }
        StringBuilder b = new StringBuilder();
        for (String line : s.issues) {
            b.append(line).append('\n');
        }
        if (s.moreIssues > 0) {
            b.append("+ ").append(s.moreIssues).append(" more");
        }
        issues.setText(b.toString().trim());
        footer.setText(s.footer);
    }
}
