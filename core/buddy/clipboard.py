"""Clipboard history.

A hidden window registers for WM_CLIPBOARDUPDATE. Each change is read and stored
unless the source marked it private: password managers set the
ExcludeClipboardContentFromMonitorProcessing / CanIncludeInClipboardHistory=0
formats, and those copies are never recorded. A copied string that looks like a
password (see looks_like_password) is skipped too.

Unstarred items expire after "clipboard.keep_minutes" (see db.clip_prune).
"""

from __future__ import annotations

import ctypes
import hashlib
import logging
import re
import threading
import time

import psutil
import win32api
import win32clipboard as wcb
import win32con
import win32gui
import win32process

from . import config, db
from .bus import bus

log = logging.getLogger("buddy.clipboard")

WM_CLIPBOARDUPDATE = 0x031D
PRIVATE_FORMATS = ("ExcludeClipboardContentFromMonitorProcessing", "Clipboard Viewer Ignore")


def _fmt(name: str) -> int:
    return wcb.RegisterClipboardFormat(name)


def _open(retries: int = 10) -> bool:
    for _ in range(retries):
        try:
            wcb.OpenClipboard()
            return True
        except Exception:
            time.sleep(0.05)
    return False


def _is_private() -> bool:
    for name in PRIVATE_FORMATS:
        if wcb.IsClipboardFormatAvailable(_fmt(name)):
            return True
    hist = _fmt("CanIncludeInClipboardHistory")
    if wcb.IsClipboardFormatAvailable(hist):
        try:
            data = wcb.GetClipboardData(hist)
            if isinstance(data, (bytes, bytearray)) and len(data) >= 4 and int.from_bytes(data[:4], "little") == 0:
                return True
        except Exception:
            return True
    return False


def _owner_app() -> str | None:
    try:
        hwnd = ctypes.windll.user32.GetClipboardOwner()
        if not hwnd:
            return None
        _, pid = win32process.GetWindowThreadProcessId(hwnd)
        return psutil.Process(pid).name().removesuffix(".exe")
    except Exception:
        return None


def classify(text: str) -> str:
    t = text.strip()
    if re.fullmatch(r"https?://\S+", t):
        return "link"
    if re.fullmatch(r"#(?:[0-9a-fA-F]{3}){1,2}|#[0-9a-fA-F]{8}|rgba?\([\d\s.,%]+\)", t):
        return "color"
    return "text"


_EMAIL = re.compile(r"[^@\s]+@[^@\s]+\.[^@\s]+")
_URL = re.compile(r"(?i)^(?:[a-z][a-z0-9+.-]*://|www\.)")
_HEX_COLOR = re.compile(r"#(?:[0-9a-fA-F]{3,4}|[0-9a-fA-F]{6}|[0-9a-fA-F]{8})")


_UUID = re.compile(r"[0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}")
_ISO_TIME = re.compile(r"\d{4}-\d{2}-\d{2}(?:[T ][\d:.]+Z?(?:[+-]\d{2}:?\d{2})?)?")
_FILE_OR_DOMAIN = re.compile(r"[\w-]+(?:\.[\w-]+)*\.[A-Za-z][A-Za-z0-9]{0,5}")
_CALL = re.compile(r"[A-Za-z_][\w.]*\(.*\)")
# Names joined by . _ or -, each part a plain word or number: x86_64-Linux, my_var, Build.v2.
_PART = r"(?:[a-z]+\d*|[A-Z]+\d*|[A-Z][a-z]+\d*|\d+)"
_JOINED = re.compile(rf"{_PART}(?:[._-]{_PART})+")
_MILD_SYMBOLS = set(".-_()'")


def looks_like_password(text: str) -> bool:
    """True for one token that reads like a password or key: 8-64 characters, no spaces, and
    either all four of lowercase, uppercase, digits and symbols, or three of them plus 12 or
    more characters or a symbol other than . - _ ( ) '.

    Conservative on purpose: password managers mark their copies private (see _is_private),
    so this is only a backstop. URLs, emails, paths, colour codes, UUIDs, dates, file names,
    domains, code identifiers and calls are never treated as passwords, and anything with a
    space or line break is ordinary text.
    """
    t = text.strip().rstrip(",;:")  # "O'Brien," copied out of a sentence
    if not 8 <= len(t) <= 64 or any(c.isspace() for c in t):
        return False
    if _URL.match(t) or _EMAIL.fullmatch(t) or _HEX_COLOR.fullmatch(t):
        return False
    # Paths: a drive letter, a backslash, a slash, or a home folder.
    if "\\" in t or "/" in t or re.match(r"[A-Za-z]:", t) or t.startswith("~"):
        return False
    if any(p.fullmatch(t) for p in (_UUID, _ISO_TIME, _FILE_OR_DOMAIN, _CALL, _JOINED)):
        return False
    symbols = {c for c in t if not c.isalnum()}
    kinds = sum((
        any(c.islower() for c in t),
        any(c.isupper() for c in t),
        any(c.isdigit() for c in t),
        bool(symbols),
    ))
    if kinds == 4:
        return True
    return kinds == 3 and (len(t) >= 12 or bool(symbols - _MILD_SYMBOLS))


def read_current() -> tuple[str, str | None, str | None] | None:
    """Returns (kind, text, image_path) for the current clipboard, or None."""
    item = _read_current()
    return item[:3] if item else None


def _read_current():
    """(kind, text, image_path, save) where save writes the image file again if it went missing."""
    if not _open():
        return None
    try:
        if _is_private():
            return None
        if wcb.IsClipboardFormatAvailable(win32con.CF_UNICODETEXT):
            text = wcb.GetClipboardData(win32con.CF_UNICODETEXT)
            if text and text.strip():
                if looks_like_password(text):
                    # Never keep something that looks like a password. Logged (without the text)
                    # so a copy that went missing from the history can be explained.
                    log.info("skipped a %d-character copy that looks like a password", len(text.strip()))
                    return None
                return classify(text), text, None, None
        if wcb.IsClipboardFormatAvailable(win32con.CF_HDROP):
            files = wcb.GetClipboardData(win32con.CF_HDROP)
            return "files", "\n".join(files), None, None
        has_image = wcb.IsClipboardFormatAvailable(win32con.CF_DIB)
    finally:
        wcb.CloseClipboard()
    if has_image:
        from PIL import ImageGrab

        img = ImageGrab.grabclipboard()
        if img is not None and hasattr(img, "save"):
            config.ensure_dirs()
            raw = img.tobytes()
            h = hashlib.sha1(raw).hexdigest()[:16]
            path = config.CLIP_IMG_DIR / f"{h}.png"
            if not path.exists():
                img.save(path)
            # An older clip of the same picture may expire, and take the file with it, before the
            # new row is stored; db.clip_add calls this under its lock to write the file again.
            return "image", None, str(path), lambda: img.save(path)
    return None


def _record() -> None:
    item = _read_current()
    if item is None:
        return
    kind, text, path, save = item
    src = _owner_app()
    h = hashlib.sha1((text or path or "").encode("utf-8", "ignore")).hexdigest()
    row = db.clip_add(kind, text, path, src, h, save_file=save)
    if row:
        # Expiring first: if old clips went, the clients get the whole new list, so the
        # expired ones leave the notch too; otherwise just the new clip.
        if db.clip_expire(notify=False):
            bus.emit_threadsafe("clipboard.changed", {"items": db.clip_list(60)})
        else:
            bus.emit_threadsafe("clipboard.added", {"item": row})


def get_text() -> str | None:
    if not _open():
        return None
    try:
        if wcb.IsClipboardFormatAvailable(win32con.CF_UNICODETEXT):
            return wcb.GetClipboardData(win32con.CF_UNICODETEXT)
        return None
    finally:
        wcb.CloseClipboard()


def set_text(text: str) -> None:
    if not _open():
        raise RuntimeError("clipboard is busy")
    try:
        wcb.EmptyClipboard()
        wcb.SetClipboardData(win32con.CF_UNICODETEXT, text)
    finally:
        wcb.CloseClipboard()


def set_image(path: str) -> None:
    import io

    from PIL import Image

    img = Image.open(path).convert("RGB")
    buf = io.BytesIO()
    img.save(buf, "BMP")
    dib = buf.getvalue()[14:]  # drop the BMP file header
    if not _open():
        raise RuntimeError("clipboard is busy")
    try:
        wcb.EmptyClipboard()
        wcb.SetClipboardData(win32con.CF_DIB, dib)
    finally:
        wcb.CloseClipboard()


def use_item(item_id: int, paste: bool = False) -> bool:
    """Put a history item back on the clipboard; optionally paste it (Ctrl+V)."""
    item = db.clip_get(item_id)
    if not item:
        return False
    if item["kind"] == "image" and item["file_path"]:
        set_image(item["file_path"])
    else:
        set_text(item["text"] or "")
    if paste:
        time.sleep(0.08)
        for vk in (win32con.VK_CONTROL, ord("V")):
            win32api.keybd_event(vk, 0, 0, 0)
        for vk in (ord("V"), win32con.VK_CONTROL):
            win32api.keybd_event(vk, 0, win32con.KEYEVENTF_KEYUP, 0)
    return True


class ClipboardWatcher(threading.Thread):
    def __init__(self) -> None:
        super().__init__(daemon=True, name="clipboard")
        self.hwnd = 0

    def run(self) -> None:
        wc = win32gui.WNDCLASS()
        wc.lpszClassName = "BuddyClipboardWatcher"
        wc.lpfnWndProc = self._wndproc
        wc.hInstance = win32api.GetModuleHandle(None)
        try:
            win32gui.RegisterClass(wc)
        except win32gui.error:
            pass  # already registered
        self.hwnd = win32gui.CreateWindow(wc.lpszClassName, "Atlas clipboard", 0, 0, 0, 0, 0,
                                          win32con.HWND_MESSAGE, 0, wc.hInstance, None)
        ctypes.windll.user32.AddClipboardFormatListener(self.hwnd)
        log.info("clipboard watcher running")
        win32gui.PumpMessages()

    def _wndproc(self, hwnd, msg, wparam, lparam):
        if msg == WM_CLIPBOARDUPDATE:
            try:
                # Apps often write several formats in a row; reading at once can block their next write.
                time.sleep(0.08)
                _record()
            except Exception:
                log.exception("clipboard read failed")
            return 0
        return win32gui.DefWindowProc(hwnd, msg, wparam, lparam)

    def stop(self) -> None:
        if self.hwnd:
            ctypes.windll.user32.RemoveClipboardFormatListener(self.hwnd)
            win32gui.PostMessage(self.hwnd, win32con.WM_QUIT, 0, 0)
