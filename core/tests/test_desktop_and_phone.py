"""New chats in the Claude desktop app (claude:// links) and the phone link (Tailscale Funnel).
Nothing is opened or run: winreg, os.startfile and the tailscale CLI are faked."""

import json
import subprocess
import sys
import types
import urllib.parse

import pytest

from buddy import phone
from buddy.agents import launch


# ---------------- desktop deep links ----------------

def test_code_url_encodes_folder_and_prompt():
    url = launch.desktop_code_url(r"C:\Users\me\My Project", "fix this & that? 100% #1")
    assert url.startswith("claude://code/new?folder=C%3A%5CUsers%5Cme%5CMy%20Project&q=")
    q = url.split("&q=", 1)[1]
    assert "&" not in q and "?" not in q and "#" not in q
    assert urllib.parse.unquote(q) == "fix this & that? 100% #1"


def test_urls_without_prompt_have_no_q():
    assert launch.desktop_code_url(r"C:\w") == "claude://code/new?folder=C%3A%5Cw"
    assert launch.desktop_chat_url("   ") == "claude://claude.ai/new"
    assert launch.desktop_chat_url("hi there/you") == "claude://claude.ai/new?q=hi%20there%2Fyou"


def test_prompt_is_trimmed_to_the_limit_without_splitting_escapes():
    q = launch.desktop_chat_url("é" * 10_000).split("?q=", 1)[1]
    assert len(q) <= launch.Q_MAX
    assert urllib.parse.unquote(q) == "é" * (len(q) // 6)  # é is two bytes, %C3%A9
    assert len(launch._encode_q("a" * 20_000)) == launch.Q_MAX


def fake_winreg(command):
    mod = types.ModuleType("winreg")
    mod.HKEY_CURRENT_USER = "HKCU"
    mod.HKEY_LOCAL_MACHINE = "HKLM"
    seen = {}

    class Key:
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    def open_key(hive, path):
        seen["key"] = (hive, path)
        if command is None:
            raise FileNotFoundError(path)
        return Key()

    mod.OpenKey = open_key
    mod.QueryValue = lambda k, name: command
    return mod, seen


def test_desktop_available_reads_the_protocol_key(monkeypatch):
    mod, seen = fake_winreg('"C:\\Apps\\Claude\\claude.exe" "%1"')
    monkeypatch.setitem(sys.modules, "winreg", mod)
    assert launch.desktop_available() is True
    assert seen["key"] == ("HKCU", r"Software\Classes\claude\shell\open\command")
    mod, _ = fake_winreg(None)
    monkeypatch.setitem(sys.modules, "winreg", mod)
    assert launch.desktop_available() is False
    mod, _ = fake_winreg("  ")
    monkeypatch.setitem(sys.modules, "winreg", mod)
    assert launch.desktop_available() is False


@pytest.fixture
def opened(monkeypatch):
    calls = {"start": [], "terminal": []}
    monkeypatch.setattr(launch.os, "startfile", lambda url: calls["start"].append(url), raising=False)
    monkeypatch.setattr(launch, "open_claude_terminal",
                        lambda cwd, args, title: calls["terminal"].append((cwd, args)))
    return calls


def test_new_desktop_code_opens_the_app(monkeypatch, opened, tmp_path):
    monkeypatch.setattr(launch, "desktop_available", lambda: True)
    msg = launch.new_desktop_code(str(tmp_path), "look at this")
    assert "Claude app" in msg and "Enter" in msg
    assert opened["start"] == [launch.desktop_code_url(str(tmp_path), "look at this")]
    assert opened["terminal"] == []


def test_new_desktop_code_checks_the_folder(monkeypatch, opened, tmp_path):
    monkeypatch.setattr(launch, "desktop_available", lambda: True)
    with pytest.raises(Exception, match="folder"):
        launch.new_desktop_code(str(tmp_path / "missing"), "x")
    assert opened["start"] == []


def test_new_desktop_code_falls_back_to_the_terminal(monkeypatch, opened, tmp_path):
    monkeypatch.setattr(launch, "desktop_available", lambda: False)
    msg = launch.new_desktop_code(str(tmp_path), "hi")
    assert "new window" in msg
    assert opened["start"] == [] and opened["terminal"] == [(str(tmp_path), ["hi"])]


def test_stale_registration_falls_back(monkeypatch, opened, tmp_path):
    monkeypatch.setattr(launch, "desktop_available", lambda: True)

    def broken(url):
        if url.startswith("claude://"):
            raise OSError("no app")
        opened["start"].append(url)

    monkeypatch.setattr(launch.os, "startfile", broken, raising=False)
    assert "new window" in launch.new_desktop_code(str(tmp_path), "hi")
    assert "browser" in launch.new_desktop_chat("hi")
    assert opened["start"] == ["https://claude.ai/new?q=hi"]


def test_new_desktop_chat(monkeypatch, opened):
    monkeypatch.setattr(launch, "desktop_available", lambda: True)
    assert "Claude app" in launch.new_desktop_chat("hello")
    assert opened["start"] == ["claude://claude.ai/new?q=hello"]
    monkeypatch.setattr(launch, "desktop_available", lambda: False)
    assert "browser" in launch.new_desktop_chat("hello")
    assert opened["start"][-1] == "https://claude.ai/new?q=hello"


def test_long_non_english_prompt_says_it_was_cut(monkeypatch, opened, tmp_path):
    # 3,000 Devanagari letters fit MESSAGE_MAX but take 9 characters each once encoded.
    copied = []
    monkeypatch.setattr(launch, "_copy_full", lambda t: copied.append(t) or True)
    monkeypatch.setattr(launch, "desktop_available", lambda: True)
    text = "न" * 3000
    msg = launch.new_desktop_chat(text)
    assert "cut off" in msg and "clipboard" in msg
    assert copied == [text]
    assert "cut off" in launch.new_desktop_code(str(tmp_path), text)


def test_cut_note_without_clipboard(monkeypatch, opened):
    monkeypatch.setattr(launch, "_copy_full", lambda t: False)
    monkeypatch.setattr(launch, "desktop_available", lambda: True)
    msg = launch.new_desktop_chat("न" * 3000)
    assert "cut off" in msg and "clipboard" not in msg


def test_prompt_that_fits_has_no_note(monkeypatch, opened):
    monkeypatch.setattr(launch, "_copy_full", lambda t: pytest.fail("nothing to copy"))
    monkeypatch.setattr(launch, "desktop_available", lambda: True)
    assert launch.new_desktop_chat("नमस्ते " * 100) == "Opened in the Claude app. Press Enter there to send."
    assert not launch._q_cut("a" * launch.Q_MAX) and launch._q_cut("a" * (launch.Q_MAX + 1))


def test_work_on_my_code_uses_the_app(monkeypatch, opened, tmp_path):
    from buddy import config
    from buddy.tools import dev

    monkeypatch.setattr(config, "REPO_DIR", tmp_path)
    monkeypatch.setattr(launch, "desktop_available", lambda: True)
    msg = dev.work_on_my_code("make it faster")
    assert "Claude app" in msg
    url = opened["start"][0]
    assert url.startswith("claude://code/new?folder=" + urllib.parse.quote(str(tmp_path), safe=""))
    prompt = urllib.parse.unquote(url.split("&q=", 1)[1])
    assert prompt.startswith("Read .buddy-requests/request-") and prompt.endswith(".md and do what it asks.")


def test_work_on_my_code_keeps_the_terminal_without_the_app(monkeypatch, opened, tmp_path):
    from buddy import config
    from buddy.tools import dev

    monkeypatch.setattr(config, "REPO_DIR", tmp_path)
    monkeypatch.setattr(launch, "desktop_available", lambda: False)
    monkeypatch.setattr(dev, "_claude_cli", lambda: r"C:\claude.exe")
    popen = []
    monkeypatch.setattr(dev.subprocess, "Popen", lambda *a, **k: popen.append(a[0]))
    assert "new window" in dev.work_on_my_code("make it faster")
    assert popen and opened["start"] == []


# ---------------- the phone link (Tailscale Funnel to the gateway) ----------------

NAME = "laptop.tail1234.ts.net"


@pytest.fixture(autouse=True)
def _phone_state(monkeypatch):
    from buddy import db, phone_auth

    monkeypatch.setattr(phone_auth, "_N", 2 ** 10)
    phone_auth._password_path().unlink(missing_ok=True)
    db.set_setting("phone.link_host", None)
    monkeypatch.setattr(phone, "_enable_link", None)


def fake_tailscale(monkeypatch, *, exe=True, backend="Running", serve=None, service=False, funnel_out=None):
    monkeypatch.setattr(phone, "tailscale_exe", lambda: r"C:\ts\tailscale.exe" if exe else None)
    monkeypatch.setattr(phone, "_service_installed", lambda: service)
    calls = []

    def run(exe_path, args, timeout=5):
        calls.append(args)
        if args[:2] == ["status", "--json"]:
            out = {"BackendState": backend, "Self": {"DNSName": NAME + "."}}
        elif args[:3] == ["serve", "status", "--json"]:
            out = serve or {}
        else:
            return subprocess.CompletedProcess(args, 0, funnel_out or "Available on the internet", "")
        return subprocess.CompletedProcess(args, 0, json.dumps(out), "")

    monkeypatch.setattr(phone, "_run", run)
    return calls


def published(port, funnel=True):
    out = {"TCP": {"443": {"HTTPS": True}},
           "Web": {f"{NAME}:443": {"Handlers": {"/": {"Proxy": f"http://127.0.0.1:{port}"}}}}}
    if funnel:
        out["AllowFunnel"] = {f"{NAME}:443": True}
    return out


def test_not_installed(monkeypatch):
    fake_tailscale(monkeypatch, exe=False)
    info = phone.link_info()
    assert info["on"] is False and info["installed"] is False
    assert info["qr_svg"] is None and info["url"] is None
    assert any("Install Tailscale" in s for s in info["steps"])
    assert info["steps"][0] == "Choose a phone password below."


def test_service_without_cli_counts_as_installed(monkeypatch):
    fake_tailscale(monkeypatch, exe=False, service=True)
    info = phone.link_info()
    assert info["installed"] is True and info["on"] is False


def test_installed_but_signed_out(monkeypatch):
    calls = fake_tailscale(monkeypatch, backend="NeedsLogin")
    info = phone.link_info()
    assert info["installed"] and not info["signed_in"] and not info["on"]
    assert any("sign in" in s for s in info["steps"])
    assert ["serve", "status", "--json"] not in calls


def test_signed_in_but_not_published(monkeypatch):
    from buddy import db

    fake_tailscale(monkeypatch, serve={})
    info = phone.link_info()
    assert info["signed_in"] and not info["on"] and info["qr_svg"] is None
    assert info["url"] == f"https://{NAME}"
    assert any("Turn on the phone link" in s for s in info["steps"])
    assert db.get_setting("phone.link_host") == NAME  # the gateway answers only to this name


def test_old_private_link_to_the_core_is_flagged(monkeypatch):
    from buddy import config

    fake_tailscale(monkeypatch, serve=published(config.PORT, funnel=False))
    info = phone.link_info()
    assert info["on"] is False and info["core_shared"] is True and info["gateway"] is False


def test_funnel_to_the_core_is_never_on(monkeypatch):
    from buddy import config

    fake_tailscale(monkeypatch, serve=published(config.PORT, funnel=True))
    info = phone.link_info()
    assert info["on"] is False and info["core_shared"] is True


def test_tailnet_only_gateway_is_not_on(monkeypatch):
    from buddy import config

    fake_tailscale(monkeypatch, serve=published(config.GATEWAY_PORT, funnel=False))
    info = phone.link_info()
    assert info["gateway"] is True and info["funnel"] is False and info["on"] is False


def test_on_gives_the_plain_link_and_its_qr(monkeypatch):
    from buddy import config, security

    fake_tailscale(monkeypatch, serve=published(config.GATEWAY_PORT))
    info = phone.link_info()
    assert info["on"] is True and info["core_shared"] is False
    assert info["url"] == f"https://{NAME}"
    assert info["qr_svg"].lstrip().startswith("<")
    assert security.TOKEN not in json.dumps(info)  # no key in the link or the code


def test_turn_on_needs_a_password(monkeypatch):
    calls = fake_tailscale(monkeypatch, serve={})
    res = phone.turn_on()
    assert res["ok"] is False and "password" in res["output"]
    assert not any(a[:1] == ["funnel"] for a in calls)
    res = phone.turn_on("short")
    assert res["ok"] is False and "8 characters" in res["output"] and "4 digits" in res["output"]


def test_turn_on_sets_the_password_then_runs_the_fixed_command(monkeypatch):
    from buddy import config, phone_auth

    calls = fake_tailscale(monkeypatch, serve={})
    res = phone.turn_on("good-password-1")
    assert phone_auth.check_password("good-password-1")
    assert ["funnel", "--bg", "--yes", str(config.GATEWAY_PORT)] in calls
    assert not any(str(config.PORT) in a for a in calls if a[:1] == ["funnel"])
    assert res["ok"] is True and "internet" in res["output"]


def test_turn_on_timeout_returns_partial_output(monkeypatch):
    from buddy import phone_auth

    fake_tailscale(monkeypatch)
    phone_auth.set_password("good-password-1")

    def slow(exe_path, args, timeout=5):
        if args[:1] == ["funnel"]:
            raise subprocess.TimeoutExpired(args, timeout, output=b"To enable, visit: https://login.tailscale.com/f/funnel?node=x")
        return subprocess.CompletedProcess(args, 0, "{}", "")

    monkeypatch.setattr(phone, "_run", slow)
    res = phone.turn_on()
    assert res["ok"] is False and "login.tailscale.com" in res["output"] and res["enable"] is True


def test_turn_on_without_tailscale(monkeypatch):
    from buddy import phone_auth

    fake_tailscale(monkeypatch, exe=False)
    phone_auth.set_password("good-password-1")
    res = phone.turn_on()
    assert res["ok"] is False and "isn't installed" in res["output"]


def test_turn_off_runs_the_fixed_command(monkeypatch):
    calls = fake_tailscale(monkeypatch, serve={})
    phone.turn_off()
    assert ["funnel", "--https=443", "off"] in calls


def test_tailscale_permission_link_is_kept_and_only_its_own(monkeypatch):
    from buddy import phone_auth

    opened = []
    phone_auth.set_password("good-password-1")
    monkeypatch.setattr(phone, "tailscale_exe", lambda: "tailscale")
    monkeypatch.setattr(phone, "link_info", lambda: {"on": False})
    monkeypatch.setattr(phone.os, "startfile", opened.append, raising=False)
    out = "Funnel is not enabled on your tailnet.\nTo enable, visit:\n\n   https://login.tailscale.com/f/funnel?node=abc123\n"
    monkeypatch.setattr(phone, "_run", lambda *a, **k: types.SimpleNamespace(stdout=out, stderr="", returncode=1))
    assert phone.turn_on()["enable"] is True
    assert phone.open_enable_page()["ok"] and opened == ["https://login.tailscale.com/f/funnel?node=abc123"]
    monkeypatch.setattr(phone, "_run", lambda *a, **k: types.SimpleNamespace(stdout="see https://evil.example/x", stderr="", returncode=0))
    assert phone.turn_on()["enable"] is False and not phone.open_enable_page()["ok"]


async def test_settings_messages_for_the_phone(monkeypatch):
    """Settings > Phone over the laptop's own channel."""
    from buddy import api, phone_auth

    fake_tailscale(monkeypatch, serve={})
    res = await api._handle_client_msg(None, {"type": "phone.password", "payload": {"password": "abc"}}, "notch")
    assert res["ok"] is False
    res = await api._handle_client_msg(None, {"type": "phone.password", "payload": {"password": "good-password-2"}}, "notch")
    assert res["ok"] is True and res["link"]["password_set"] is True
    assert phone_auth.check_password("good-password-2")
    status = await api._handle_client_msg(None, {"type": "phone.status", "payload": {}}, "notch")
    assert status["password_set"] is True and status["devices"] == []
