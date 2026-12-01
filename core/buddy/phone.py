"""The phone link: one fixed address that works on any network, with nothing to install on the phone.

Tailscale Funnel publishes https://<laptop>.<tailnet>.ts.net on the internet and forwards it to
Atlas's phone gateway (gateway.py, 127.0.0.1:GATEWAY_PORT). The core itself (config.PORT) is never
published: the gateway lets in only phones that know the password and were approved on the laptop.

Only fixed commands run here; nothing from a client reaches a command line.
"""

from __future__ import annotations

import io
import json
import os
import re
import shutil
import subprocess
from pathlib import Path
from typing import Any

from . import config, db, phone_auth

SERVE_TIMEOUT = 30
# Tailscale asks its owner once, on its own website, before a laptop may publish anything.
_ENABLE_LINK = re.compile(r"https://login\.tailscale\.com/[A-Za-z0-9/_?=&%.-]+")
_enable_link: str | None = None


def tailscale_exe() -> str | None:
    """tailscale.exe, from PATH or the installer's default folder (the installer doesn't
    always put it on PATH for programs that were already running)."""
    found = shutil.which("tailscale")
    if found:
        return found
    for root in (os.environ.get("ProgramFiles", r"C:\Program Files"),
                 os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)")):
        p = Path(root) / "Tailscale" / "tailscale.exe"
        if p.is_file():
            return str(p)
    return None


def _service_installed() -> bool:
    try:
        import winreg
    except ImportError:
        return False
    try:
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"SYSTEM\CurrentControlSet\Services\Tailscale"):
            return True
    except OSError:
        return False


def _run(exe: str, args: list[str], timeout: float = 5) -> subprocess.CompletedProcess:
    return subprocess.run([exe, *args], capture_output=True, text=True, timeout=timeout,
                          creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))


def _port_of(proxy: Any) -> int | None:
    m = re.search(r":(\d+)/?$", str(proxy or "").strip())
    return int(m.group(1)) if m else None


def _read_serve(serve: dict[str, Any], name: str) -> dict[str, bool]:
    """What Tailscale publishes: the gateway at https://<name>/, whether that is on the internet
    (Funnel), and whether anything still forwards to the core's own port."""
    web = serve.get("Web") or {}
    site = web.get(f"{name}:443") or {}
    root = (site.get("Handlers") or {}).get("/") or {}
    gateway = _port_of(root.get("Proxy")) == config.GATEWAY_PORT
    funnel = bool((serve.get("AllowFunnel") or {}).get(f"{name}:443"))
    core_shared = any(_port_of((h or {}).get("Proxy")) == config.PORT
                      for s in web.values() for h in ((s or {}).get("Handlers") or {}).values())
    return {"gateway": gateway, "funnel": funnel and gateway, "core_shared": core_shared}


def tailscale_state() -> dict[str, Any]:
    """{installed, signed_in, name, gateway, funnel, core_shared}: what is set up so far.
    Only reads: 'tailscale status' and 'tailscale serve status'."""
    exe = tailscale_exe()
    state: dict[str, Any] = {"installed": bool(exe) or _service_installed(), "signed_in": False,
                             "name": None, "gateway": False, "funnel": False, "core_shared": False}
    if not exe:
        return state
    try:
        status = json.loads(_run(exe, ["status", "--json"]).stdout or "{}")
    except Exception:
        return state
    # "Running" means signed in and connected; "NeedsLogin" and "Stopped" mean not yet.
    state["signed_in"] = status.get("BackendState") == "Running"
    state["name"] = (status.get("Self") or {}).get("DNSName", "").rstrip(".").lower() or None
    if not state["signed_in"] or not state["name"]:
        return state
    if db.get_setting("phone.link_host") != state["name"]:
        db.set_setting("phone.link_host", state["name"])  # the gateway answers only to this name
    try:
        serve = json.loads(_run(exe, ["serve", "status", "--json"]).stdout or "{}")
    except Exception:
        return state
    state.update(_read_serve(serve, state["name"]))
    return state


def _steps(state: dict[str, Any]) -> list[str]:
    first = [] if phone_auth.password_set() else ["Choose a phone password below."]
    if not state["installed"]:
        return [*first, "Install Tailscale on this laptop (tailscale.com/download) and sign in. Your phone doesn't need it.",
                "Press Turn on the phone link."]
    if not state["signed_in"]:
        return [*first, "Open Tailscale on this laptop and sign in. Your phone doesn't need it.",
                "Press Turn on the phone link."]
    return [*first, "Press Turn on the phone link.",
            "The first time, Tailscale asks you to allow it: press Allow on Tailscale, then press Turn on the phone link again."]


def _qr_svg(url: str) -> str:
    import qrcode
    import qrcode.image.svg

    img = qrcode.make(url, image_factory=qrcode.image.svg.SvgPathImage, box_size=8, border=2)
    buf = io.BytesIO()
    img.save(buf)
    return buf.getvalue().decode()


def link_info() -> dict[str, Any]:
    """Everything Settings > Phone shows. The QR code holds only the plain link: no key, no secret."""
    state = tailscale_state()
    on = bool(state["funnel"] and state["name"])
    info: dict[str, Any] = {**state, "on": on, "password_set": phone_auth.password_set(),
                            "short_pin": phone_auth.saved_short_pin(),
                            "url": f"https://{state['name']}" if state["name"] else None,
                            "qr_svg": None, "enable": bool(_enable_link),
                            "devices": phone_auth.devices(), "steps": [],
                            "signin": phone_auth.limiter.state()}
    if on:
        info["qr_svg"] = _qr_svg(info["url"] + "/")
    else:
        info["steps"] = _steps(state)
    return info


def turn_on(password: str | None = None) -> dict[str, Any]:
    """Sets the password (when given), then publishes the gateway with
    'tailscale funnel --bg --yes <gateway port>'. That replaces whatever https://<name>/ forwarded
    to before (the old private link to the core)."""
    global _enable_link
    if password:
        res = phone_auth.set_password(password)
        if not res["ok"]:
            return {"ok": False, "output": res["error"], "enable": False, "link": link_info()}
    if not phone_auth.password_set():
        return {"ok": False, "output": "Choose a phone password first.", "enable": False, "link": link_info()}
    exe = tailscale_exe()
    if not exe:
        return {"ok": False, "output": "Tailscale isn't installed on this laptop.", "enable": False, "link": link_info()}
    try:
        res = _run(exe, ["funnel", "--bg", "--yes", str(config.GATEWAY_PORT)], timeout=SERVE_TIMEOUT)
        output, ok = (res.stdout or "") + (res.stderr or ""), res.returncode == 0
    except subprocess.TimeoutExpired as e:
        # Funnel waits when it isn't allowed for this laptop yet; its output has the link to allow it.
        partial = "".join(x.decode(errors="replace") if isinstance(x, bytes) else x
                          for x in (e.stdout, e.stderr) if x)
        output, ok = partial + "\n(Tailscale is still waiting. Press Allow on Tailscale, then try again.)", False
    except OSError as e:
        output, ok = f"Couldn't run Tailscale: {e}", False
    found = _ENABLE_LINK.search(output)
    _enable_link = found.group(0) if found else None
    return {"ok": ok, "output": output.strip()[-2000:], "enable": bool(_enable_link), "link": link_info()}


def turn_off() -> dict[str, Any]:
    """Takes the link off the internet: 'tailscale funnel --https=443 off'."""
    exe = tailscale_exe()
    if not exe:
        return {"ok": False, "output": "Tailscale isn't installed on this laptop.", "link": link_info()}
    try:
        res = _run(exe, ["funnel", "--https=443", "off"], timeout=SERVE_TIMEOUT)
        output, ok = (res.stdout or "") + (res.stderr or ""), res.returncode == 0
    except (subprocess.TimeoutExpired, OSError) as e:
        output, ok = f"Couldn't run Tailscale: {e}", False
    return {"ok": ok, "output": output.strip()[-2000:], "link": link_info()}


def open_enable_page() -> dict[str, Any]:
    """Open the page where the user allows the phone link. Only the link Tailscale itself gave."""
    if not _enable_link:
        return {"ok": False}
    os.startfile(_enable_link)
    return {"ok": True}
