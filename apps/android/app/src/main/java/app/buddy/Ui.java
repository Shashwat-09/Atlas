package app.buddy;

import android.app.Activity;
import android.net.Uri;
import android.view.View;
import android.view.Window;

import androidx.core.graphics.Insets;
import androidx.core.view.ViewCompat;
import androidx.core.view.WindowCompat;
import androidx.core.view.WindowInsetsCompat;
import androidx.core.view.WindowInsetsControllerCompat;

final class Ui {
    private Ui() {}

    /** Draw behind the system bars (black), with light icons on every Android version. */
    static void edgeToEdge(Activity activity) {
        WindowCompat.enableEdgeToEdge(activity.getWindow());
        lightIcons(activity);
    }

    static void lightIcons(Activity activity) {
        Window window = activity.getWindow();
        WindowInsetsControllerCompat bars = WindowCompat.getInsetsController(window, window.getDecorView());
        bars.setAppearanceLightStatusBars(false);
        bars.setAppearanceLightNavigationBars(false);
    }

    /** Keep content clear of the status bar, the navigation bar, the camera cut-out and the keyboard. */
    static void padForBars(View view) {
        ViewCompat.setOnApplyWindowInsetsListener(view, (v, insets) -> {
            Insets i = insets.getInsets(WindowInsetsCompat.Type.systemBars()
                    | WindowInsetsCompat.Type.displayCutout()
                    | WindowInsetsCompat.Type.ime());
            v.setPadding(i.left, i.top, i.right, i.bottom);
            return WindowInsetsCompat.CONSUMED;
        });
        ViewCompat.requestApplyInsets(view);
    }

    /** True for a link on the laptop's own origin (the one the app was built for). */
    static boolean isBuddyOrigin(Uri uri) {
        if (uri == null || uri.getScheme() == null || uri.getHost() == null) return false;
        Uri origin = Uri.parse(BuildConfig.BUDDY_ORIGIN);
        return uri.getScheme().equalsIgnoreCase(origin.getScheme())
                && uri.getHost().equalsIgnoreCase(origin.getHost())
                && port(uri) == port(origin);
    }

    private static int port(Uri uri) {
        if (uri.getPort() != -1) return uri.getPort();
        return "http".equalsIgnoreCase(uri.getScheme()) ? 80 : 443;
    }
}
