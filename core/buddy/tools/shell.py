"""Run a PowerShell command (always asks first, output capped, 60 s limit)."""

from __future__ import annotations

import subprocess
import threading

from .registry import current_call, tool


_running: set[subprocess.Popen] = set()


def _kill(p: subprocess.Popen) -> None:
    """The command and everything it started."""
    subprocess.run(["taskkill", "/PID", str(p.pid), "/T", "/F"], capture_output=True, timeout=10,
                   creationflags=subprocess.CREATE_NO_WINDOW)


def stop_running() -> None:
    """End every command that is still running, without waiting. (A stopped request ends only its own:
    see registry.ToolCall.)"""
    for p in list(_running):
        threading.Thread(target=_kill, args=(p,), daemon=True).start()


@tool("run_command", "Run a PowerShell command on the laptop and return its output. Use only when no other tool fits.",
      {"command": {"type": "string"}, "cwd": {"type": "string"}}, ["command"], risk="confirm",
      summary_fn=lambda a: f"PowerShell{(' in ' + a['cwd']) if a.get('cwd') else ''}:\n{a.get('command', '')}")
def run_command(command: str, cwd: str | None = None) -> str:
    p = subprocess.Popen(["powershell", "-NoProfile", "-NonInteractive", "-Command", command], cwd=cwd or None,
                         stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                         creationflags=subprocess.CREATE_NO_WINDOW)
    _running.add(p)
    call = current_call.get()
    if call is not None:
        # A finished command's number may already belong to another program: don't kill that.
        call.on_stop(lambda: _kill(p) if p in _running else None)
    try:
        stdout, stderr = p.communicate(timeout=60)
    except subprocess.TimeoutExpired:
        _kill(p)
        return "The command took longer than 60 seconds and was stopped."
    finally:
        _running.discard(p)
    out = (stdout or "") + (("\n[stderr]\n" + stderr) if (stderr or "").strip() else "")
    return f"exit {p.returncode}\n{out.strip()[:6000]}"
