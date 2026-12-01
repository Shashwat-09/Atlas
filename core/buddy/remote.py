"""Control this laptop's screen from anywhere, with Chrome Remote Desktop.

Chrome Remote Desktop is free, works on Windows 11 Home (which can't host Remote
Desktop), and runs as a Windows service, so it works even at the lock screen. You
reach the laptop from the Chrome Remote Desktop app or remotedesktop.google.com/access
on any phone or computer signed in to the same Google account, then type its PIN.

Atlas never installs it and never sees the PIN: setup happens on Google's page,
where Windows asks for your OK to install the host and you choose the PIN. Atlas
only opens that page, reports whether the host is installed and running, and checks
the one thing that breaks remote access most often: the laptop falling asleep.
"""

from __future__ import annotations

import logging
import os
import re
import subprocess
from typing import Any

log = logging.getLogger("buddy.remote")

ACCESS_URL = "https://remotedesktop.google.com/access"  # setup on the laptop, and connecting from anywhere
SERVICE = "chromoting"  # the Chrome Remote Desktop host service

_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def _run(args: list[str], timeout: float = 8) -> str:
    try:
        p = subprocess.run(args, capture_output=True, text=True, timeout=timeout, creationflags=_NO_WINDOW)
        return (p.stdout or "") + (p.stderr or "")
    except (OSError, subprocess.SubprocessError) as e:
        log.info("%s failed: %s", args[0], e)
        return ""


def host_state() -> str:
    """"missing", "stopped" or "running", from the Windows service list."""
    out = _run(["sc", "query", SERVICE])
    if not out or "1060" in out or "does not exist" in out.lower():  # 1060: the service isn't installed
        return "missing"
    return "running" if re.search(r"STATE\s*:\s*4\s+RUNNING", out) else "stopped"


def sleep_minutes() -> dict[str, int | None]:
    """Minutes before the laptop sleeps, plugged in and on battery (0 means never)."""
    out = _run(["powercfg", "/query", "SCHEME_CURRENT", "SUB_SLEEP", "STANDBYIDLE"])

    def read(label: str) -> int | None:
        m = re.search(rf"Current {label} Power Setting Index:\s*0x([0-9a-fA-F]+)", out)
        return int(m.group(1), 16) // 60 if m else None

    return {"plugged_in": read("AC"), "battery": read("DC")}


_last: dict[str, Any] | None = None  # the latest status, for snapshots that must not wait


def cached_status() -> dict[str, Any]:
    """The last known status, without running anything (safe on the event loop)."""
    return dict(_last) if _last else {"chrome_remote_desktop": "unknown", "ready": False, "access_url": ACCESS_URL,
                                      "sleep_plugged_in_minutes": None, "sleep_battery_minutes": None,
                                      "anydesk": False}


def status() -> dict[str, Any]:
    """Fresh status. Runs sc and powercfg: call it from a worker thread."""
    global _last
    state = host_state()
    sleep = sleep_minutes()
    _last = {
        "chrome_remote_desktop": state,
        "ready": state == "running",
        "sleep_plugged_in_minutes": sleep["plugged_in"],
        "sleep_battery_minutes": sleep["battery"],
        "access_url": ACCESS_URL,
        "anydesk": _anydesk() is not None,
    }
    return dict(_last)


def _anydesk() -> str | None:
    for base in (os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)"),
                 os.environ.get("ProgramFiles", r"C:\Program Files")):
        p = os.path.join(base, "AnyDesk", "AnyDesk.exe")
        if os.path.exists(p):
            return p
    return None


def open_setup() -> dict[str, Any]:
    """Open Google's setup page in Chrome (the host install and the PIN happen there, by you)."""
    from .agents.launch import _find_chrome

    chrome = _find_chrome()
    try:
        if chrome:
            subprocess.Popen([chrome, ACCESS_URL], creationflags=_NO_WINDOW)
        else:
            os.startfile(ACCESS_URL)
    except OSError as e:
        return {"ok": False, "message": f"Couldn't open the setup page: {e}"}
    st = status()
    if st["ready"]:
        msg = "Chrome Remote Desktop is already set up. The page lists this laptop."
    else:
        msg = ("The setup page is open in Chrome. Sign in, click Turn on under \"Set up remote access\", "
               "allow the install, then name this laptop and choose a PIN.")
    return {"ok": True, "message": msg, **st}


def phone_tip(st: dict[str, Any] | None = None) -> str:
    st = st or status()
    if not st["ready"]:
        return "Set up Chrome Remote Desktop on the laptop first (Settings > Remote control)."
    sleep = st.get("sleep_plugged_in_minutes")
    if sleep:
        return (f"Ready. The laptop sleeps after {sleep} minutes even when plugged in, and then can't be "
                "reached. Set Sleep to Never for 'plugged in' in Windows power settings.")
    return "Ready. Open Chrome Remote Desktop on your phone, tap this laptop and type its PIN."
