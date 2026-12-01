package app.buddy;

import java.io.IOException;
import java.net.HttpURLConnection;
import java.net.URL;

/** Asks the laptop's link whether Atlas answers. Runs on a background thread. */
final class Reach {
    private static final int TIMEOUT_MS = 6000;

    private Reach() {}

    /**
     * True when the laptop answers. Any reply counts (a login page or a redirect too), except
     * 502-504: that is Tailscale answering while Atlas itself isn't running.
     */
    static boolean check(String link) {
        HttpURLConnection conn = null;
        try {
            int hash = link.indexOf('#');
            URL url = new URL(hash >= 0 ? link.substring(0, hash) : link);
            conn = (HttpURLConnection) url.openConnection();
            conn.setConnectTimeout(TIMEOUT_MS);
            conn.setReadTimeout(TIMEOUT_MS);
            conn.setInstanceFollowRedirects(false);
            conn.setUseCaches(false);
            conn.setRequestProperty("User-Agent", "BuddyAndroid/" + BuildConfig.VERSION_NAME);
            int code = conn.getResponseCode();
            return code > 0 && code != 502 && code != 503 && code != 504;
        } catch (IOException | RuntimeException e) {
            return false;
        } finally {
            if (conn != null) conn.disconnect();
        }
    }
}
