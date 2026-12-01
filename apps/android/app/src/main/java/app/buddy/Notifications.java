package app.buddy;

/** Whether Atlas can notify on this phone, so the app asks Android only when it can. */
final class Notifications {
    private Notifications() {}

    /**
     * Atlas's notifications are web push, and they reach the app only through Chrome running it as
     * a Trusted Web Activity. The built-in WebView (buddyMode=webview, or a phone with no browser
     * that supports Trusted Web Activities) has no web push, so asking would promise nothing.
     */
    static boolean possible(String mode, boolean trustedWebActivityBrowser) {
        return !"webview".equals(mode) && trustedWebActivityBrowser;
    }
}
