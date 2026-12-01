package app.buddy;

import android.Manifest;
import android.content.Context;
import android.content.Intent;
import android.content.SharedPreferences;
import android.content.pm.PackageManager;
import android.net.ConnectivityManager;
import android.net.Network;
import android.net.Uri;
import android.os.Build;
import android.os.Bundle;
import android.os.Handler;
import android.os.Looper;
import android.os.SystemClock;

import com.google.androidbrowserhelper.trusted.LauncherActivity;
import com.google.androidbrowserhelper.trusted.TwaLauncher;
import com.google.androidbrowserhelper.trusted.TwaProviderPicker;

import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;

/**
 * Opens Atlas's phone page full screen.
 *
 * First it checks that the laptop answers; if not, it shows "Can't reach your laptop" with Retry
 * (and retries by itself when the phone's network changes or the app comes back). Then it opens
 * the page in Chrome as a Trusted Web Activity (no address bar once the site's
 * /.well-known/assetlinks.json matches this app), or in {@link WebActivity} when the phone has no
 * browser that supports that, or when the app was built with buddyMode=webview.
 */
public class LaunchActivity extends LauncherActivity {
    private static final int REQ_NOTIFICATIONS = 1;
    private static final String PREFS = "buddy";
    private static final String ASKED_NOTIFICATIONS = "asked_notifications";
    /** registerDefaultNetworkCallback reports the current network at once; ignore that one. */
    private static final long NETWORK_SETTLE_MS = 2500;

    private final Handler main = new Handler(Looper.getMainLooper());
    private final ExecutorService io = Executors.newSingleThreadExecutor();
    private StatusPanel panel;
    private boolean checking;
    private boolean opened;
    private ConnectivityManager.NetworkCallback networkCallback;
    private long watchingSince;

    @Override
    protected boolean shouldLaunchImmediately() {
        return false; // check the laptop first
    }

    @Override
    protected void onCreate(Bundle savedInstanceState) {
        super.onCreate(savedInstanceState);
        if (isFinishing()) return; // the library closes extra copies of this screen
        Ui.lightIcons(this);
        setContentView(R.layout.activity_launch);
        Ui.padForBars(findViewById(R.id.root));
        panel = new StatusPanel(findViewById(R.id.status_panel), this::check);
        panel.showChecking();
        if (!askForNotifications()) check();
    }

    @Override
    protected void onResume() {
        super.onResume();
        if (panel != null && panel.isOffline()) check();
    }

    @Override
    protected void onDestroy() {
        stopWatchingNetwork();
        main.removeCallbacksAndMessages(null);
        io.shutdownNow();
        super.onDestroy();
    }

    /**
     * Android 13+: ask once for notifications, only when they can work here (see
     * {@link Notifications#possible}). Returns true while the question is on screen.
     */
    private boolean askForNotifications() {
        if (Build.VERSION.SDK_INT < 33) return false;
        if (!Notifications.possible(BuildConfig.BUDDY_MODE, hasTrustedWebActivityBrowser())) return false;
        if (checkSelfPermission(Manifest.permission.POST_NOTIFICATIONS) == PackageManager.PERMISSION_GRANTED) {
            return false;
        }
        SharedPreferences prefs = getSharedPreferences(PREFS, MODE_PRIVATE);
        if (prefs.getBoolean(ASKED_NOTIFICATIONS, false)) return false;
        prefs.edit().putBoolean(ASKED_NOTIFICATIONS, true).apply();
        requestPermissions(new String[] {Manifest.permission.POST_NOTIFICATIONS}, REQ_NOTIFICATIONS);
        return true;
    }

    private boolean hasTrustedWebActivityBrowser() {
        try {
            return TwaProviderPicker.pickProvider(getPackageManager()).launchMode
                    == TwaProviderPicker.LaunchMode.TRUSTED_WEB_ACTIVITY;
        } catch (RuntimeException e) {
            return false;
        }
    }

    @Override
    public void onRequestPermissionsResult(int requestCode, String[] permissions, int[] results) {
        super.onRequestPermissionsResult(requestCode, permissions, results);
        if (requestCode == REQ_NOTIFICATIONS) check(); // go on either way
    }

    private void check() {
        if (checking || opened || isFinishing()) return;
        checking = true;
        panel.showChecking();
        final String link = getLaunchingUrl().toString();
        io.execute(() -> {
            final boolean ok = Reach.check(link);
            main.post(() -> {
                checking = false;
                if (isFinishing() || isDestroyed()) return;
                if (ok) {
                    open();
                } else {
                    panel.showOffline();
                    watchNetwork();
                }
            });
        });
    }

    private void open() {
        opened = true;
        stopWatchingNetwork();
        if ("webview".equals(BuildConfig.BUDDY_MODE)) {
            openWebView(getLaunchingUrl());
            finish();
        } else {
            launchTwa(); // closes this screen once Chrome is up
        }
    }

    private void openWebView(Uri link) {
        startActivity(new Intent(this, WebActivity.class).putExtra(WebActivity.EXTRA_URL, link.toString()));
    }

    /** No browser on the phone can run a Trusted Web Activity: use the built-in WebView. */
    @Override
    protected TwaLauncher.FallbackStrategy getFallbackStrategy() {
        return (context, builder, providerPackage, done) -> {
            openWebView(builder.getUri());
            if (done != null) done.run();
        };
    }

    /** While offline, try again by itself when the phone gets a (new) network. */
    private void watchNetwork() {
        if (networkCallback != null) return;
        ConnectivityManager cm = (ConnectivityManager) getSystemService(Context.CONNECTIVITY_SERVICE);
        if (cm == null) return;
        watchingSince = SystemClock.elapsedRealtime();
        networkCallback = new ConnectivityManager.NetworkCallback() {
            @Override
            public void onAvailable(Network network) {
                if (SystemClock.elapsedRealtime() - watchingSince < NETWORK_SETTLE_MS) return;
                main.postDelayed(() -> {
                    if (panel != null && panel.isOffline()) check();
                }, 1500);
            }
        };
        try {
            cm.registerDefaultNetworkCallback(networkCallback);
        } catch (RuntimeException e) {
            networkCallback = null; // Retry still works
        }
    }

    private void stopWatchingNetwork() {
        if (networkCallback == null) return;
        ConnectivityManager cm = (ConnectivityManager) getSystemService(Context.CONNECTIVITY_SERVICE);
        try {
            if (cm != null) cm.unregisterNetworkCallback(networkCallback);
        } catch (RuntimeException ignored) {
            // already gone
        }
        networkCallback = null;
    }
}
