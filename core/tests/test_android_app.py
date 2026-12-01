"""The Android app (apps/android): the link it opens, what the build lets into the APK, and when it
asks for notifications.

The APK is downloaded by anyone who has the phone link (the phone gateway serves it at
/download/buddy.apk), so its link must be the gateway's plain link: no #t=<master key> pairing link
of the old core, no query, no user@.
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
from pathlib import Path
from urllib.parse import urlsplit

import pytest

from buddy import config

ANDROID = config.REPO_DIR / "apps" / "android"


def _prop(name: str) -> str:
    for line in (ANDROID / "gradle.properties").read_text(encoding="utf-8").splitlines():
        if line.startswith(name + "="):
            return line.split("=", 1)[1].strip()
    raise AssertionError(f"{name} not in gradle.properties")


def test_the_app_opens_the_gateway_link_itself():
    """It used to open /phone/, the old core page that paired with the master key."""
    for url in (_prop("buddyUrl"),
                re.search(r'findProperty\("buddyUrl"\) \?: "([^"]+)"', (ANDROID / "app" / "build.gradle")
                          .read_text(encoding="utf-8")).group(1)):
        u = urlsplit(url)
        assert u.scheme == "https" and u.hostname.endswith(".ts.net"), url
        assert u.path == "/" and not u.query and not u.fragment and "@" not in u.netloc, url
        assert u.port is None, url  # the gateway behind Funnel, never the core's own port


def test_the_docs_send_the_android_files_through_the_gateway_only():
    readme = (ANDROID / "README.md").read_text(encoding="utf-8")
    script = (ANDROID / "tools" / "build-apk.ps1").read_text(encoding="utf-8")
    handoff = (config.REPO_DIR / "HANDOFF.md").read_text(encoding="utf-8")
    android_notes = handoff[handoff.index("## Android app"):]
    for text in (readme, script, android_notes):
        assert "#t=" not in text
        assert "/phone/" not in text
        assert "pairing token" not in text
    assert "core/buddy/gateway.py" in readme and "core/buddy/gateway.py" in script
    assert "@app.get" not in readme  # no sketch that adds routes to the core
    assert "Never add these to `core/buddy/api.py`" in readme
    assert "In that case build with `-Mode webview`" not in readme  # the WebView can't notify


def _gradle_env() -> dict[str, str] | None:
    env = dict(os.environ)
    sdk = env.get("ANDROID_HOME") or env.get("ANDROID_SDK_ROOT") or os.path.join(env.get("LOCALAPPDATA", ""),
                                                                                  "Android", "Sdk")
    if not sdk or not Path(sdk).is_dir() or not (shutil.which("java") or env.get("JAVA_HOME")):
        return None
    env["ANDROID_HOME"] = sdk
    return env


def _gradle(env: dict[str, str], url: str | None) -> subprocess.CompletedProcess:
    wrapper = ANDROID / ("gradlew.bat" if os.name == "nt" else "gradlew")
    args = [str(wrapper), "help", "--offline", "--console=plain", "-q"]
    if url is not None:
        args.append(f"-PbuddyUrl={url}")
    return subprocess.run(args, cwd=ANDROID, env=env, capture_output=True, text=True, timeout=300)


def test_the_build_refuses_a_link_that_carries_a_secret():
    """A #t=<key> link built into the APK would be downloadable by anyone with the phone link."""
    env = _gradle_env()
    if env is None:
        pytest.skip("No Android SDK or Java here")
    plain = _gradle(env, None)
    if plain.returncode != 0:
        pytest.skip("Gradle can't configure the project offline here: " + plain.stdout[-300:] + plain.stderr[-300:])
    for url in ("https://laptop.example.ts.net/#t=SECRETKEY123", "https://laptop.example.ts.net/phone/#t=SECRETKEY123",
                "https://laptop.example.ts.net/?t=SECRETKEY123", "https://SECRETKEY123@laptop.example.ts.net/",
                "https://laptop.example.ts.net/#"):
        r = _gradle(env, url)
        out = r.stdout + r.stderr
        assert r.returncode != 0, url
        assert "plain link" in out, out[-500:]
        assert "SECRETKEY123" not in out


_NOTIFY_TEST = """
package app.buddy;

public class NotifyCheck {
    public static void main(String[] args) {
        String got = Notifications.possible("twa", true) + " " + Notifications.possible("twa", false) + " "
                + Notifications.possible("webview", true) + " " + Notifications.possible("webview", false);
        System.out.println(got);
    }
}
"""


def test_notifications_are_asked_for_only_where_they_can_work(tmp_path):
    """The WebView has no web push: asking there promised notifications that never came."""
    javac, java = shutil.which("javac"), shutil.which("java")
    if not javac or not java:
        pytest.skip("No JDK here")
    src = ANDROID / "app" / "src" / "main" / "java" / "app" / "buddy" / "Notifications.java"
    test = tmp_path / "NotifyCheck.java"
    test.write_text(_NOTIFY_TEST, encoding="utf-8")
    out_dir = tmp_path / "classes"
    built = subprocess.run([javac, "-d", str(out_dir), str(src), str(test)], capture_output=True, text=True,
                           timeout=120)
    assert built.returncode == 0, built.stderr
    ran = subprocess.run([java, "-cp", str(out_dir), "app.buddy.NotifyCheck"], capture_output=True, text=True,
                         timeout=60)
    assert ran.returncode == 0, ran.stderr
    assert ran.stdout.split() == ["true", "false", "false", "false"]
    launch = (ANDROID / "app" / "src" / "main" / "java" / "app" / "buddy" / "LaunchActivity.java").read_text(
        encoding="utf-8")
    ask = launch[launch.index("private boolean askForNotifications()"):]
    ask = ask[:ask.index("requestPermissions(")]
    assert "Notifications.possible(BuildConfig.BUDDY_MODE, hasTrustedWebActivityBrowser())" in ask
