package app.buddy;

import android.Manifest;
import android.annotation.SuppressLint;
import android.app.Activity;
import android.app.DownloadManager;
import android.content.ActivityNotFoundException;
import android.content.ClipData;
import android.content.Context;
import android.content.Intent;
import android.content.pm.PackageManager;
import android.graphics.Bitmap;
import android.net.Uri;
import android.os.Build;
import android.os.Bundle;
import android.os.Environment;
import android.webkit.CookieManager;
import android.webkit.MimeTypeMap;
import android.webkit.PermissionRequest;
import android.webkit.RenderProcessGoneDetail;
import android.webkit.URLUtil;
import android.webkit.ValueCallback;
import android.webkit.WebChromeClient;
import android.webkit.WebResourceError;
import android.webkit.WebResourceRequest;
import android.webkit.WebResourceResponse;
import android.webkit.WebSettings;
import android.webkit.WebView;
import android.webkit.WebViewClient;
import android.window.OnBackInvokedDispatcher;
import android.widget.Toast;

import java.net.URISyntaxException;
import java.util.ArrayList;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Set;

/**
 * Atlas's phone page in the built-in WebView: used when the phone has no browser that can run a
 * Trusted Web Activity, or when the app is built with buddyMode=webview.
 *
 * Microphone (asks Android, then lets only the laptop's page use it), file upload, downloads,
 * Back goes back in the page first, no pull-to-refresh, and an offline screen with Retry.
 */
public class WebActivity extends Activity {
    static final String EXTRA_URL = "url";
    private static final int REQ_FILE = 10;
    private static final int REQ_MIC = 11;

    private WebView web;
    private StatusPanel panel;
    private Uri startUri;
    private String failedUrl;
    private boolean pageFailed;
    private ValueCallback<Uri[]> fileCallback;
    private PermissionRequest pendingMic;
    private Object backCallback;

    @Override
    protected void onCreate(Bundle savedInstanceState) {
        super.onCreate(savedInstanceState);
        Ui.edgeToEdge(this);
        setContentView(R.layout.activity_web);
        Ui.padForBars(findViewById(R.id.root));
        panel = new StatusPanel(findViewById(R.id.status_panel), this::retry);

        String link = getIntent().getStringExtra(EXTRA_URL);
        startUri = Uri.parse(link != null ? link : BuildConfig.BUDDY_URL);
        if (!Ui.isBuddyOrigin(startUri)) startUri = Uri.parse(BuildConfig.BUDDY_URL);

        web = findViewById(R.id.web);
        setUpWebView();
        registerBack();

        panel.showChecking();
        if (savedInstanceState == null || web.restoreState(savedInstanceState) == null) {
            web.loadUrl(startUri.toString());
        }
    }

    @SuppressLint("SetJavaScriptEnabled")
    private void setUpWebView() {
        WebView.setWebContentsDebuggingEnabled(BuildConfig.DEBUG);
        WebSettings s = web.getSettings();
        s.setJavaScriptEnabled(true);
        s.setDomStorageEnabled(true);
        s.setMediaPlaybackRequiresUserGesture(false);
        s.setAllowFileAccess(false);
        s.setAllowContentAccess(false);
        s.setGeolocationEnabled(false);
        s.setSupportMultipleWindows(false);
        s.setJavaScriptCanOpenWindowsAutomatically(false);
        s.setMixedContentMode(WebSettings.MIXED_CONTENT_NEVER_ALLOW);
        s.setUserAgentString(s.getUserAgentString() + " BuddyAndroid/" + BuildConfig.VERSION_NAME);

        CookieManager cookies = CookieManager.getInstance();
        cookies.setAcceptCookie(true);
        cookies.setAcceptThirdPartyCookies(web, false);

        // No pull-to-refresh: the WebView has none, and over-scroll glow is off too.
        web.setOverScrollMode(WebView.OVER_SCROLL_NEVER);
        web.setBackgroundColor(getColor(R.color.buddy_black));

        web.setWebViewClient(new BuddyClient());
        web.setWebChromeClient(new BuddyChrome());
        web.setDownloadListener(this::download);
    }

    // ---------------- pages, links and errors ----------------

    private final class BuddyClient extends WebViewClient {
        @Override
        public boolean shouldOverrideUrlLoading(WebView view, WebResourceRequest request) {
            Uri uri = request.getUrl();
            if (Ui.isBuddyOrigin(uri)) return false; // the laptop's pages stay in the app
            openOutside(uri);
            return true;
        }

        @Override
        public void onPageStarted(WebView view, String url, Bitmap favicon) {
            pageFailed = false;
        }

        @Override
        public void onPageFinished(WebView view, String url) {
            if (!pageFailed) {
                failedUrl = null;
                panel.hide();
            }
            CookieManager.getInstance().flush();
        }

        @Override
        public void onReceivedError(WebView view, WebResourceRequest request, WebResourceError error) {
            if (request.isForMainFrame()) showOffline(request.getUrl());
        }

        @Override
        public void onReceivedHttpError(WebView view, WebResourceRequest request, WebResourceResponse response) {
            int code = response.getStatusCode();
            // Tailscale answers 502-504 when the laptop is on but Atlas isn't running.
            if (request.isForMainFrame() && code >= 502 && code <= 504) showOffline(request.getUrl());
        }

        @Override
        public boolean onRenderProcessGone(WebView view, RenderProcessGoneDetail detail) {
            // The page's process died (often low memory). Start again with a fresh WebView.
            startActivity(new Intent(WebActivity.this, WebActivity.class)
                    .putExtra(EXTRA_URL, startUri.toString()));
            finish();
            return true;
        }
    }

    private void showOffline(Uri url) {
        pageFailed = true;
        failedUrl = url.toString();
        panel.showOffline();
    }

    private void retry() {
        String target = failedUrl != null ? failedUrl : startUri.toString();
        panel.showChecking();
        pageFailed = false;
        web.loadUrl(target);
    }

    /** Links to other sites, mail, phone numbers and app links open outside Atlas. */
    private void openOutside(Uri uri) {
        String scheme = uri.getScheme() == null ? "" : uri.getScheme().toLowerCase();
        Intent intent;
        try {
            if (scheme.equals("intent")) {
                intent = Intent.parseUri(uri.toString(), Intent.URI_INTENT_SCHEME);
                intent.setComponent(null);
                intent.setSelector(null);
            } else if (scheme.equals("https") || scheme.equals("http") || scheme.equals("mailto")
                    || scheme.equals("tel") || scheme.equals("sms") || scheme.equals("geo")) {
                intent = new Intent(Intent.ACTION_VIEW, uri);
            } else {
                return; // javascript:, file:, content:, blob: and the like are never opened
            }
            intent.addCategory(Intent.CATEGORY_BROWSABLE);
            startActivity(intent);
        } catch (URISyntaxException | ActivityNotFoundException | SecurityException e) {
            Toast.makeText(this, R.string.no_app_for_link, Toast.LENGTH_SHORT).show();
        }
    }

    // ---------------- microphone and file upload ----------------

    private final class BuddyChrome extends WebChromeClient {
        @Override
        public void onPermissionRequest(PermissionRequest request) {
            boolean wantsMic = false;
            for (String r : request.getResources()) {
                if (PermissionRequest.RESOURCE_AUDIO_CAPTURE.equals(r)) wantsMic = true;
            }
            if (!wantsMic || !Ui.isBuddyOrigin(request.getOrigin())) {
                request.deny();
                return;
            }
            if (checkSelfPermission(Manifest.permission.RECORD_AUDIO) == PackageManager.PERMISSION_GRANTED) {
                request.grant(new String[] {PermissionRequest.RESOURCE_AUDIO_CAPTURE});
                return;
            }
            if (pendingMic != null) pendingMic.deny();
            pendingMic = request;
            requestPermissions(new String[] {Manifest.permission.RECORD_AUDIO}, REQ_MIC);
        }

        @Override
        public void onPermissionRequestCanceled(PermissionRequest request) {
            if (pendingMic == request) pendingMic = null;
        }

        @Override
        public boolean onShowFileChooser(WebView view, ValueCallback<Uri[]> callback, FileChooserParams params) {
            if (fileCallback != null) fileCallback.onReceiveValue(null);
            fileCallback = callback;
            Intent pick = new Intent(Intent.ACTION_GET_CONTENT);
            pick.addCategory(Intent.CATEGORY_OPENABLE);
            String[] types = mimeTypes(params.getAcceptTypes());
            if (types.length == 1) {
                pick.setType(types[0]);
            } else {
                pick.setType("*/*");
                if (types.length > 1) pick.putExtra(Intent.EXTRA_MIME_TYPES, types);
            }
            pick.putExtra(Intent.EXTRA_ALLOW_MULTIPLE, params.getMode() == FileChooserParams.MODE_OPEN_MULTIPLE);
            try {
                startActivityForResult(Intent.createChooser(pick, getString(R.string.choose_file)), REQ_FILE);
            } catch (ActivityNotFoundException e) {
                fileCallback = null;
                callback.onReceiveValue(null);
            }
            return true;
        }
    }

    /** accept="image/*,.pdf" → ["image/*", "application/pdf"]. */
    private static String[] mimeTypes(String[] accept) {
        Set<String> out = new LinkedHashSet<>();
        if (accept != null) {
            for (String item : accept) {
                if (item == null) continue;
                for (String part : item.split(",")) {
                    String t = part.trim().toLowerCase();
                    if (t.startsWith(".")) t = MimeTypeMap.getSingleton().getMimeTypeFromExtension(t.substring(1));
                    if (t != null && !t.isEmpty()) out.add(t);
                }
            }
        }
        return out.toArray(new String[0]);
    }

    @Override
    public void onRequestPermissionsResult(int requestCode, String[] permissions, int[] results) {
        super.onRequestPermissionsResult(requestCode, permissions, results);
        if (requestCode != REQ_MIC || pendingMic == null) return;
        PermissionRequest request = pendingMic;
        pendingMic = null;
        if (results.length > 0 && results[0] == PackageManager.PERMISSION_GRANTED) {
            request.grant(new String[] {PermissionRequest.RESOURCE_AUDIO_CAPTURE});
        } else {
            request.deny();
            Toast.makeText(this, R.string.mic_denied, Toast.LENGTH_LONG).show();
        }
    }

    @Override
    protected void onActivityResult(int requestCode, int resultCode, Intent data) {
        super.onActivityResult(requestCode, resultCode, data);
        if (requestCode != REQ_FILE || fileCallback == null) return;
        Uri[] picked = null;
        if (resultCode == RESULT_OK && data != null) {
            ClipData clip = data.getClipData();
            if (clip != null && clip.getItemCount() > 0) {
                List<Uri> uris = new ArrayList<>();
                for (int i = 0; i < clip.getItemCount(); i++) {
                    Uri u = clip.getItemAt(i).getUri();
                    if (u != null) uris.add(u);
                }
                picked = uris.toArray(new Uri[0]);
            } else if (data.getData() != null) {
                picked = new Uri[] {data.getData()};
            }
        }
        fileCallback.onReceiveValue(picked);
        fileCallback = null;
    }

    // ---------------- downloads ----------------

    private void download(String url, String userAgent, String contentDisposition, String mimeType, long length) {
        Uri uri = Uri.parse(url);
        if (!Ui.isBuddyOrigin(uri) || Build.VERSION.SDK_INT < 29) {
            // Older Android needs a storage permission for Downloads; let the browser do it.
            if ("https".equalsIgnoreCase(uri.getScheme())) openOutside(uri);
            return;
        }
        String name = URLUtil.guessFileName(url, contentDisposition, mimeType);
        DownloadManager.Request request = new DownloadManager.Request(uri);
        String cookie = CookieManager.getInstance().getCookie(url);
        if (cookie != null) request.addRequestHeader("Cookie", cookie);
        request.addRequestHeader("User-Agent", userAgent);
        if (mimeType != null && !mimeType.isEmpty()) request.setMimeType(mimeType);
        request.setTitle(name);
        request.setNotificationVisibility(DownloadManager.Request.VISIBILITY_VISIBLE_NOTIFY_COMPLETED);
        request.setDestinationInExternalPublicDir(Environment.DIRECTORY_DOWNLOADS, name);
        DownloadManager dm = (DownloadManager) getSystemService(Context.DOWNLOAD_SERVICE);
        try {
            dm.enqueue(request);
            Toast.makeText(this, R.string.downloading, Toast.LENGTH_SHORT).show();
        } catch (RuntimeException e) {
            openOutside(uri);
        }
    }

    // ---------------- Back ----------------

    private void registerBack() {
        if (Build.VERSION.SDK_INT >= 33) {
            android.window.OnBackInvokedCallback callback = this::goBack;
            getOnBackInvokedDispatcher().registerOnBackInvokedCallback(
                    OnBackInvokedDispatcher.PRIORITY_DEFAULT, callback);
            backCallback = callback;
        }
    }

    @SuppressWarnings("deprecation")
    @Override
    public void onBackPressed() {
        goBack(); // Android 12 and older
    }

    /** Back steps back through the page's history, then closes the app. */
    private void goBack() {
        if (!panel.isOffline() && web.canGoBack()) {
            web.goBack();
        } else {
            finish();
        }
    }

    // ---------------- lifecycle ----------------

    @Override
    protected void onSaveInstanceState(Bundle outState) {
        super.onSaveInstanceState(outState);
        web.saveState(outState);
    }

    @Override
    protected void onResume() {
        super.onResume();
        web.onResume();
        if (panel.isOffline()) retry(); // came back after starting the laptop
    }

    @Override
    protected void onPause() {
        web.onPause();
        CookieManager.getInstance().flush();
        super.onPause();
    }

    @Override
    protected void onDestroy() {
        if (Build.VERSION.SDK_INT >= 33 && backCallback != null) {
            getOnBackInvokedDispatcher().unregisterOnBackInvokedCallback(
                    (android.window.OnBackInvokedCallback) backCallback);
        }
        if (fileCallback != null) fileCallback.onReceiveValue(null);
        fileCallback = null;
        if (pendingMic != null) pendingMic.deny();
        pendingMic = null;
        web.destroy();
        super.onDestroy();
    }
}
