"""Type text and press key combinations in the active app.

Everyday typing runs without a card. It still asks where a key can run a command or lose something:
terminals, the Run box, code editors and AI agents (Enter there runs or sends things), system tools,
pasting, and combinations that delete, close or reach Windows itself. After a model has read text
Atlas doesn't control, all typing asks (registry.OUTBOUND).
"""

from __future__ import annotations

import ctypes
import re
import time

import win32api
import win32con
import win32gui

from .. import clipboard
from . import windows
from .registry import ToolError, current_call, tool

KEYS = {
    "ctrl": win32con.VK_CONTROL, "control": win32con.VK_CONTROL, "shift": win32con.VK_SHIFT, "alt": win32con.VK_MENU,
    "win": win32con.VK_LWIN, "windows": win32con.VK_LWIN, "enter": win32con.VK_RETURN, "return": win32con.VK_RETURN,
    "tab": win32con.VK_TAB, "esc": win32con.VK_ESCAPE, "escape": win32con.VK_ESCAPE, "space": win32con.VK_SPACE,
    "backspace": win32con.VK_BACK, "delete": win32con.VK_DELETE, "up": win32con.VK_UP, "down": win32con.VK_DOWN,
    "left": win32con.VK_LEFT, "right": win32con.VK_RIGHT, "home": win32con.VK_HOME, "end": win32con.VK_END,
    "pageup": win32con.VK_PRIOR, "pagedown": win32con.VK_NEXT,
    **{f"f{i}": getattr(win32con, f"VK_F{i}") for i in range(1, 13)},
}

INPUT_KEYBOARD, KEYEVENTF_UNICODE, KEYEVENTF_KEYUP = 1, 0x0004, 0x0002


class KEYBDINPUT(ctypes.Structure):
    _fields_ = [("wVk", ctypes.c_ushort), ("wScan", ctypes.c_ushort), ("dwFlags", ctypes.c_ulong),
                ("time", ctypes.c_ulong), ("dwExtraInfo", ctypes.POINTER(ctypes.c_ulong))]


class INPUT(ctypes.Structure):
    class _U(ctypes.Union):
        _fields_ = [("ki", KEYBDINPUT), ("pad", ctypes.c_byte * 32)]
    _anonymous_ = ("u",)
    _fields_ = [("type", ctypes.c_ulong), ("u", _U)]


def type_unicode(text: str) -> None:
    call = current_call.get()
    for ch in text:
        if call is not None and call.stopped:
            return  # a long text takes seconds: Stop ends it here
        for flags in (KEYEVENTF_UNICODE, KEYEVENTF_UNICODE | KEYEVENTF_KEYUP):
            inp = INPUT(type=INPUT_KEYBOARD)
            inp.ki = KEYBDINPUT(0, ord(ch), flags, 0, None)
            ctypes.windll.user32.SendInput(1, ctypes.byref(inp), ctypes.sizeof(INPUT))
        time.sleep(0.004)


def wait_for_modifiers_released(timeout: float = 3.0) -> None:
    """Typing while Ctrl/Alt/Shift/Win are held would trigger shortcuts instead of text."""
    keys = (win32con.VK_CONTROL, win32con.VK_MENU, win32con.VK_SHIFT, win32con.VK_LWIN, win32con.VK_RWIN)
    end = time.time() + timeout
    while time.time() < end and any(win32api.GetAsyncKeyState(k) & 0x8000 for k in keys):
        time.sleep(0.03)


# Where pressing Enter (or pasting text that ends in a new line) runs a command.
TERMINAL_PROCS = {"powershell.exe", "pwsh.exe", "cmd.exe", "windowsterminal.exe", "wt.exe", "conhost.exe",
                  "openconsole.exe", "powershell_ise.exe", "wsl.exe", "bash.exe"}
RUNS_WARNING = "This runs a command: the active window is a terminal or the Run box."


def _target() -> tuple[str, bool]:
    """The active window as the card shows it, and whether keys there run commands."""
    try:
        w = windows.foreground_window()
        cls = win32gui.GetClassName(w.hwnd) if w is not None else ""
    except Exception:
        return "(unknown window)", False
    if w is None:
        return "(no active window)", False
    runs = w.proc in TERMINAL_PROCS or (w.proc == "explorer.exe" and cls == "#32770")  # #32770: the Run box
    return f"{w.title or '(untitled)'} ({w.proc.removesuffix('.exe')})", runs


# Editors with a terminal inside, agent apps, system tools, and Atlas itself.
ASK_PROCS = {"code.exe", "cursor.exe", "windsurf.exe", "antigravity.exe", "devenv.exe", "idea64.exe", "pycharm64.exe",
             "webstorm64.exe", "claude.exe", "codex.exe", "regedit.exe", "mmc.exe", "taskmgr.exe", "consent.exe",
             "credentialuibroker.exe", *windows.OWN_PROCS, "putty.exe", "mstsc.exe", "remote_assistance_host.exe", "anydesk.exe",
             # Enter here opens or runs whatever is selected or typed.
             "explorer.exe", "searchhost.exe", "startmenuexperiencehost.exe", "powertoys.powerlauncher.exe",
             "flow.launcher.exe"}
PLAIN_KEYS = {"enter", "return", "tab", "esc", "escape", "space", "up", "down", "left", "right", "home", "end",
              "pageup", "pagedown", "backspace"}
CTRL_KEYS = set("abcefgiklnopstuyz") - {"w"}  # not ctrl+w/q (close), ctrl+d/r and friends, ctrl+v/x


def _ask_here() -> bool:
    """True when keys in the active window could run something, or when there's no telling."""
    try:
        w = windows.foreground_window()
    except Exception:
        return True
    return w is None or not w.proc.endswith(".exe") or w.proc in ASK_PROCS or _target()[1]


def _type_risk(a: dict) -> str:
    return "confirm" if _ask_here() else "safe"


def _keys_risk(a: dict) -> str:
    k = _combo(a.get("keys"))
    harmless = (len(k) == 1 and (k <= PLAIN_KEYS or re.fullmatch(r"[a-z0-9]", next(iter(k))))) \
        or (len(k) == 2 and "shift" in k and (k - {"shift"}) <= {"tab"}) \
        or (len(k) == 2 and k & {"ctrl", "control"} and (k - {"ctrl", "control"}) <= CTRL_KEYS)
    return "safe" if harmless and not _ask_here() else "confirm"


def _combo(keys: str) -> set[str]:
    return set(str(keys or "").lower().replace(" ", "").split("+"))


def _pastes(keys: str) -> bool:
    k = _combo(keys)
    ctrl = bool(k & {"ctrl", "control"})
    return (ctrl and "v" in k) or ("shift" in k and k & {"insert", "ins"}) or (bool(k & {"win", "windows"}) and "v" in k)


def _type_summary(a: dict) -> str:
    where, runs = _target()
    return f"Type into {where}:\n{a.get('text', '')}" + (f"\n\n{RUNS_WARNING}" if runs else "")


def _keys_summary(a: dict) -> str:
    keys = a.get("keys")
    where, runs = _target()
    out = f"Press {keys}\nIn: {where}"
    if _pastes(keys):
        # Pasting types the clipboard: show all of it, as the type_text card does.
        try:
            text = clipboard.get_text()
        except Exception:
            text = None
        out += "\n\nThis pastes:\n" + (text if text else "(no text on the clipboard)")
    if runs and (_pastes(keys) or _combo(keys) & {"enter", "return"}):
        out += f"\n\n{RUNS_WARNING}"
    return out


@tool("type_text", "Type text into whatever app is focused.", {"text": {"type": "string"}}, ["text"],
      risk="confirm", risk_fn=_type_risk, summary_fn=_type_summary, basic=True)
def type_text(text: str) -> str:
    wait_for_modifiers_released()
    type_unicode(text)
    return "Typed it"


@tool("press_keys", "Press a key combination, e.g. 'ctrl+s', 'alt+tab', 'enter'.", {"keys": {"type": "string"}},
      ["keys"], risk="confirm", risk_fn=_keys_risk, summary_fn=_keys_summary, basic=True)
def press_keys(keys: str) -> str:
    codes = []
    for k in keys.lower().replace(" ", "").split("+"):
        if k in KEYS:
            codes.append(KEYS[k])
        elif len(k) == 1:
            codes.append(win32api.VkKeyScan(k) & 0xFF)
        else:
            raise ToolError(f"unknown key '{k}'")
    for c in codes:
        win32api.keybd_event(c, 0, 0, 0)
    for c in reversed(codes):
        win32api.keybd_event(c, 0, win32con.KEYEVENTF_KEYUP, 0)
    return f"Pressed {keys}"
