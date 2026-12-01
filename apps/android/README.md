# Atlas for Android

The app is called Atlas (it was Buddy). Its package stays `in.buddy.app` and the Java package `app.buddy`, so a new build installs over the old app and keeps its settings.

A small app that opens Atlas's phone link (`https://laptop-nnroaie1.tail05f645.ts.net/` by default) full screen. That link is the **phone gateway** (`core/buddy/gateway.py`, port 47610, published with Settings > Phone > Turn On the Phone Link). The phone signs in there with the phone password and an OK on the laptop. iPhone users add the same link to the home screen instead (Share > Add to Home Screen).

- **Package:** `in.buddy.app`, minSdk 24 (Android 7), targetSdk 36.
- **Size:** about 170 KB.
- **Permissions:** internet, network state, microphone, notifications (asked once on Android 13+).

## How it works

1. **Checks the laptop first.** `LaunchActivity` asks the link for an answer (6 s timeout).
   - No answer, or 502-504 (Tailscale is up but Atlas isn't running), shows **"Can't reach your laptop"** with **Retry**.
   - It also retries by itself when the phone's network changes or the app comes back to the front.
2. **Opens the page in Chrome as a Trusted Web Activity** (`buddyMode=twa`, the default), using android-browser-helper.
   - No address bar once the site serves the matching `/.well-known/assetlinks.json`.
   - Chrome handles the microphone, file upload, downloads and notifications, and shares the sign-in cookie with Chrome (sign in once, in either).
   - Pull-to-refresh is off through the page's `overscroll-behavior: none`.
3. **Falls back to its own WebView** (`WebActivity`) when the phone has no browser that can run a Trusted Web Activity, or always with `buddyMode=webview`. The WebView has:
   - Microphone: asks Android, then lets only the laptop's page use it.
   - File upload (multiple files, `accept` types).
   - Downloads to Downloads on Android 10 and later; older phones hand them to the browser.
   - Back steps back through the page, then closes the app.
   - No pull-to-refresh.
   - The same offline screen when a page fails to load.
   - Links to other sites open in the browser.
4. **The link opens in the app.** Links to the laptop's host open in the app (App Links, `autoVerify`).
5. **Notifications** are web push, so they work only in Chrome mode. The app asks Android for them only when Chrome mode will be used; the WebView has no web push.

The icon is the notch's face: two periwinkle eyes on near-black, as an adaptive icon with a themed (monochrome) layer.

## Build

Needs JDK 17+ and the Android SDK (platform 36 and build-tools). On this laptop:

- The SDK is at `%LOCALAPPDATA%\Android\Sdk`.
- Gradle 9.3.1 and AGP 9.1 come through the wrapper (cached in `%USERPROFILE%\.gradle`).

Steps:

1. **Make the release key, once.** This writes `%USERPROFILE%\.buddy-android\buddy-release.jks` and `keystore.properties` with a random password; the password is never printed.
   ```powershell
   powershell -ExecutionPolicy Bypass -File apps\android\tools\new-keystore.ps1
   ```
   **Back both files up.** Every update must be signed with the same key, or phones refuse to update and `assetlinks.json` stops matching.
2. **Build the signed APK.**
   ```powershell
   powershell -ExecutionPolicy Bypass -File apps\android\tools\build-apk.ps1
   ```
   It runs `gradlew assembleRelease` (R8 on) and checks the signature with apksigner. Then it rewrites `apps\android\assetlinks.json` from the APK's certificate and copies the APK to `<repo>\.buddy-requests\Atlas.apk` (git-ignored).

   Options:
   - `-Url https://other.ts.net/` changes the link. It must be the phone gateway's link, with no `#...`, `?...` or `user@` part: the build refuses those, because anyone with the link can download the APK.
   - `-Mode webview` skips Chrome (no notifications then).
   - `-OutDir <folder>` copies the APK somewhere else.

   Bump `buddyVersionCode` in `gradle.properties` before handing out a new APK.

Plain Gradle works too: `gradlew assembleRelease -PbuddyUrl=... -PbuddyMode=twa|webview`. Without the key file, the release APK comes out unsigned.

## What the phone gateway serves

Both are exact routes in `core/buddy/gateway.py` (the phone gateway, 127.0.0.1:47610), with no sign-in. They answer 404 until the files exist.

- **`GET /.well-known/assetlinks.json`**: the file `apps/android/assetlinks.json` as `application/json`, 200 with no redirect, at the root of the link. It names package `in.buddy.app` and the release key's SHA-256: `C8:E2:39:F1:78:87:F6:DE:01:7C:7A:44:FA:F5:22:98:22:C6:DE:C3:32:FD:58:37:46:96:C2:86:28:F3:11:FF`.
- **`GET /download/atlas.apk`** (and `/download/buddy.apk`, the link from before the rename): `<repo>/.buddy-requests/Atlas.apk` (or `Atlas.apk` until the first Atlas build) as `application/vnd.android.package-archive`, downloaded as `Atlas.apk`. The APK holds no secret, only the link.

**Never add these to `core/buddy/api.py`, and never put the core's own port (47600) on Tailscale serve or Funnel.** The core takes the master key and can change settings, secrets and hooks; only the gateway is made for the internet.

**Address bar.** Chrome checks `assetlinks.json` through Google's Digital Asset Links service, so it must be reachable from the internet. Turning on the phone link (Settings > Phone) does that, through the gateway. Until then Chrome shows a thin address bar at the top; the app still works.

## Test without touching the live Atlas

Plain `http://` is allowed only for `localhost` / `127.0.0.1`, for tests.

1. Start a test core on another port: `BUDDY_PORT=47731 BUDDY_DATA_DIR=<temp> uv run python -m buddy --no-voice --no-clipboard`. Its phone gateway is on 47741 (core port + 10). Set a test phone password in that core's Settings > Phone (`settings.html?port=47731`).
2. Build and install a test APK, then forward the gateway's port:
   ```
   gradlew assembleDebug -PbuddyUrl=http://localhost:47741/ -PbuddyMode=webview
   adb install -r app\build\outputs\apk\debug\app-debug.apk
   adb reverse tcp:47741 tcp:47741
   ```
   Sign in on the emulator with the test password and allow it in the test core's notch.
   The AVD `buddy_test` (Android 14, Google APIs, with Chrome) was made for this.

To try the Chrome path on an emulator without Chrome's first-run screen, run:

```
adb shell "echo '_ --disable-fre --no-first-run --disable-digital-asset-link-verification-for-url=https://example.com' > /data/local/tmp/chrome-command-line"
adb shell am set-debug-app --persistent com.android.chrome
```
