"""Opening agents from the notch: new chats in the Claude desktop app (or, without it, Claude
Code in a new terminal window and Claude in the browser), and Chrome's extensions page for
setting up Atlas's extension.

Claude Code can't be typed into from outside its own terminal, so continuing a finished
session means a new window running `claude --resume <id> --fork-session`.
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import urllib.parse
from pathlib import Path

from .. import config

SESSION_ID = re.compile(r"^[A-Za-z0-9_-]{1,128}$")


def _fail(message: str):
    # Imported here, not at the top: the tools package imports this module (dev.py), so a
    # top-level import would go in a circle. Raising ToolError keeps dev.py's errors the same.
    from ..tools.registry import ToolError

    raise ToolError(message)


def _claude_cli() -> str:
    """The real claude.exe. The npm 'claude' command is a PowerShell script, and new
    terminal windows refuse to run scripts under Windows' default execution policy."""
    home = Path.home()
    found = shutil.which("claude")
    candidates = [home / ".local" / "bin" / "claude.exe"]
    if found:
        f = Path(found)
        candidates += [f.parent / "node_modules" / "@anthropic-ai" / "claude-code" / "bin" / "claude.exe"]
        if f.suffix.lower() == ".exe":
            candidates.insert(0, f)
    for c in candidates:
        if c.is_file():
            return str(c)
    _fail("Claude Code isn't installed (claude.exe wasn't found)")


# PowerShell treats the curly single quotes like a plain apostrophe, so any of them would
# end a quoted string early. Doubling one keeps it as a literal character.
PS_QUOTES = "'‘’‚‛"
_PS_QUOTE_RE = re.compile(f"([{PS_QUOTES}])")


def _ps_quote(s: str) -> str:
    return "'" + _PS_QUOTE_RE.sub(r"\1\1", s) + "'"


def _clean_arg(s: str) -> str:
    """Windows PowerShell 5.1 rebuilds the command line for native programs without escaping
    double quotes or a trailing backslash, so either would split or swallow the argument.
    Line breaks become spaces so the whole text stays one argument."""
    s = " ".join(s.replace("\r", "\n").split("\n"))
    return s.replace('"', "'").rstrip("\\")


def _clean_title(title: str) -> str:
    return re.sub(f"[\\x00-\\x1f\";`${PS_QUOTES}]", "", title).strip()[:60] or "Claude Code"


def build_terminal_command(exe: str, args: list[str], cwd: str, title: str,
                           wt_path: str | None) -> tuple[list[str], bool]:
    """(argv, use_wt) for a new window that runs exe with args in cwd and stays open."""
    parts = [_ps_quote(exe)]
    for a in args:
        a = _clean_arg(a)
        if a:  # PowerShell 5.1 drops empty arguments anyway
            parts.append(_ps_quote(a))
    ps = "& " + " ".join(parts)
    title = _clean_title(title)
    # Windows Terminal treats ';' as its own command separator, anywhere on its command line.
    if wt_path and ";" not in ps + cwd:
        return [wt_path, "-w", "new", "--title", title, "-d", cwd,
                "powershell", "-NoLogo", "-NoExit", "-Command", ps], True
    ps = f"$Host.UI.RawUI.WindowTitle = {_ps_quote(title)}; {ps}"
    return ["powershell", "-NoLogo", "-NoExit", "-Command", ps], False


def open_claude_terminal(cwd: str, args: list[str], title: str) -> None:
    exe = _claude_cli()
    argv, use_wt = build_terminal_command(exe, args, cwd, title, shutil.which("wt"))
    # A fresh, ordinary session: drop markers inherited from any Claude Code that started Atlas
    # (they turn off transcript saving and make it act as a child session).
    env = {k: v for k, v in os.environ.items() if not k.upper().startswith(("CLAUDECODE", "CLAUDE_CODE_"))}
    if use_wt:
        subprocess.Popen(argv, cwd=cwd, env=env)
    else:
        subprocess.Popen(argv, cwd=cwd, env=env, creationflags=subprocess.CREATE_NEW_CONSOLE)


def _prompt_arg(text: str) -> list[str]:
    text = text.strip()
    if not text:
        return []
    # Text starting with '-' would be read as an option; a leading space keeps it a prompt.
    return [" " + text if text.startswith("-") else text]


def _check_dir(cwd: str | None) -> str:
    if not cwd or not os.path.isdir(cwd):
        _fail("That folder doesn't exist")
    return cwd


def continue_session(session_id: str, cwd: str | None, text: str = "") -> str:
    if not SESSION_ID.match(session_id or ""):
        _fail("That session can't be continued")
    cwd = _check_dir(cwd)
    name = os.path.basename(cwd.rstrip("\\/")) or cwd
    # --fork-session gives the new window its own copy of the chat, so a session still open in
    # its original terminal isn't written to from two places at once.
    open_claude_terminal(cwd, ["--resume", session_id, "--fork-session", *_prompt_arg(text)], f"Claude: {name}")
    return "Opened a copy of this chat in a new window."


def new_code_chat(cwd: str | None, text: str = "") -> str:
    cwd = _check_dir(cwd or str(Path.home()))
    name = os.path.basename(cwd.rstrip("\\/")) or cwd
    open_claude_terminal(cwd, _prompt_arg(text), f"Claude: {name}")
    return f"Opened Claude Code in {name} in a new window."


def new_claude_chat(text: str = "") -> str:
    text = text.strip()
    url = f"https://claude.ai/new?q={urllib.parse.quote(text)}" if text else "https://claude.ai/new"
    os.startfile(url)
    return "Opened a new Claude chat in your browser."


# ---- the Claude desktop app (claude:// deep links) ----
# Documented links: claude://code/new?folder=...&q=... opens a new Code session (the app asks
# to confirm the folder), and claude://claude.ai/new?q=... opens a new chat. Both only prefill:
# the user presses Enter to send, so nothing runs without them seeing it.

DESKTOP_KEY = r"Software\Classes\claude\shell\open\command"
# The app accepts about 14,000 characters in q; longer links are cut off or refused.
Q_MAX = 14_000


def desktop_available() -> bool:
    """True when the Claude desktop app has registered the claude:// protocol for this user."""
    try:
        import winreg
    except ImportError:  # not Windows
        return False
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, DESKTOP_KEY) as k:
            command = winreg.QueryValue(k, None)
    except OSError:
        return False
    return bool(command and command.strip())


def _encode_q(text: str) -> str:
    """URL-encoded prompt, cut so the encoded form fits in Q_MAX. Cutting the encoded text
    could split a %XX escape, so whole characters are dropped instead."""
    out, size = [], 0
    for ch in text.strip():
        part = urllib.parse.quote(ch, safe="")
        if size + len(part) > Q_MAX:
            break
        out.append(part)
        size += len(part)
    return "".join(out)


def _q_cut(text: str) -> bool:
    """True when the prompt is too long for a link and _encode_q drops its end. Letters outside
    English take 6-12 characters each once encoded, so this can happen well below 4,000."""
    return len(urllib.parse.quote(text.strip(), safe="")) > Q_MAX


CUT_NOTE = " The message was too long for a link, so the end was cut off."


def _copy_full(text: str) -> bool:
    """Put the whole prompt on the clipboard, so a cut link loses nothing. False if that failed."""
    try:
        from .. import clipboard

        clipboard.set_text(text.strip())
        return True
    except Exception:
        return False


def _cut_note(text: str) -> str:
    if not _q_cut(text):
        return ""
    return CUT_NOTE + (" The full text is on your clipboard." if _copy_full(text) else "")


def desktop_code_url(cwd: str, text: str = "") -> str:
    url = "claude://code/new?folder=" + urllib.parse.quote(cwd, safe="")
    q = _encode_q(text)
    return url + ("&q=" + q if q else "")


def desktop_chat_url(text: str = "") -> str:
    q = _encode_q(text)
    return "claude://claude.ai/new" + ("?q=" + q if q else "")


def new_desktop_code(cwd: str | None, text: str = "") -> str:
    """A new Code session in the Claude app; a terminal when the app isn't installed."""
    cwd = os.path.abspath(_check_dir(cwd or str(Path.home())))
    if desktop_available():
        try:
            os.startfile(desktop_code_url(cwd, text))
        except OSError:
            pass  # the registration is stale; the terminal still works
        else:
            if text.strip():
                return "Opened in the Claude app. Confirm the folder there and press Enter." + _cut_note(text)
            return "Opened a new Code session in the Claude app. Confirm the folder there."
    return new_code_chat(cwd, text)


def new_desktop_chat(text: str = "") -> str:
    """A new chat in the Claude app; claude.ai in the browser when the app isn't installed."""
    if desktop_available():
        try:
            os.startfile(desktop_chat_url(text))
        except OSError:
            pass
        else:
            if text.strip():
                return "Opened in the Claude app. Press Enter there to send." + _cut_note(text)
            return "Opened a new chat in the Claude app."
    return new_claude_chat(text)


def _find_chrome() -> str | None:
    roots = [os.environ.get("ProgramFiles", r"C:\Program Files"),
             os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)"),
             os.environ.get("LOCALAPPDATA", "")]
    for root in roots:
        if root:
            p = Path(root) / "Google" / "Chrome" / "Application" / "chrome.exe"
            if p.is_file():
                return str(p)
    try:
        import winreg

        key = r"SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths\chrome.exe"
        for hive in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
            try:
                with winreg.OpenKey(hive, key) as k:
                    path = winreg.QueryValue(k, None)
                if path and Path(path).is_file():
                    return path
            except OSError:
                continue
    except ImportError:
        pass
    return None


def chrome_setup() -> str:
    chrome = _find_chrome()
    if not chrome:
        _fail("Google Chrome wasn't found on this laptop")
    folder = config.REPO_DIR / "apps" / "chrome-extension"
    if not folder.is_dir():
        _fail("Atlas's Chrome extension folder is missing")
    subprocess.Popen([chrome, "chrome://extensions"])
    os.startfile(str(folder))
    return ("Chrome's extensions page and the extension folder are open. In Chrome, turn on Developer mode "
            "(top right), click Load unpacked and choose that folder. Then allow the connection in the notch.")
