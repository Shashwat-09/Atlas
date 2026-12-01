"""Install / remove Atlas's hooks in Claude Code and Codex.

Rules: back the file up before the first change, merge (never overwrite other
hooks), and recognise Atlas's own entries so uninstall removes only those.
"""

from __future__ import annotations

import json
import shutil
import sys
import time
from pathlib import Path

from .. import config, security

HOME = Path.home()
CLAUDE_SETTINGS = HOME / ".claude" / "settings.json"
CODEX_HOOKS = HOME / ".codex" / "hooks.json"
ANTIGRAVITY_HOOKS = HOME / ".gemini" / "config" / "hooks.json"
ANTIGRAVITY_KEY = "buddy"
RELAY = Path(__file__).with_name("hook_relay.py")
MARK = f"127.0.0.1:{config.PORT}/hooks/"

# Hook timeout for permission requests: longer than the longest wait the notch offers (5 min),
# so changing the wait in Settings never needs a reinstall.
PERMISSION_TIMEOUT = 330

# PostToolUseFailure is listed so a failed step still shows in the notch and still carries
# queued messages. Installs made before it was added pick it up when hooks are reinstalled.
CLAUDE_STATUS_EVENTS = ["SessionStart", "UserPromptSubmit", "PreToolUse", "PostToolUse", "PostToolUseFailure",
                        "Notification", "Stop", "SubagentStart", "SubagentStop", "SessionEnd"]
CODEX_EVENTS = ["SessionStart", "UserPromptSubmit", "PreToolUse", "PostToolUse", "PermissionRequest", "Stop",
                "SessionEnd"]


def _load(path: Path) -> dict:
    if not path.exists():
        return {}
    text = path.read_text(encoding="utf-8-sig").strip()  # tolerate a BOM
    return json.loads(text) if text else {}


def _backup(path: Path) -> Path | None:
    if not path.exists():
        return None
    dest = path.with_name(path.name + f".buddy-backup-{time.strftime('%Y%m%d-%H%M%S')}-{time.time_ns() % 1_000_000:06d}")
    shutil.copy2(path, dest)
    return dest


def _write(path: Path, data: dict) -> None:
    import os
    import tempfile

    target = path.resolve() if path.is_symlink() else path  # keep a symlinked settings file a symlink
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=target.name + ".", suffix=".tmp", dir=target.parent)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write(json.dumps(data, indent=2) + "\n")
    os.replace(tmp, target)


def _strip_buddy(hooks: dict, is_ours) -> dict:
    out = {}
    for event, groups in hooks.items():
        kept_groups = []
        for g in groups or []:
            hooks_in = g.get("hooks", []) if isinstance(g, dict) else []
            if not any(is_ours(h) for h in hooks_in):
                kept_groups.append(g)  # untouched, even if empty
                continue
            inner = [h for h in hooks_in if not is_ours(h)]
            if inner:
                kept_groups.append({**g, "hooks": inner})
        if kept_groups or not groups:
            out[event] = kept_groups if kept_groups else groups
    return out


def _claude_is_ours(h: dict) -> bool:
    return MARK in str(h.get("url", "")) or "hook_relay.py" in str(h.get("command", ""))


def _codex_is_ours(h: dict) -> bool:
    return "hook_relay.py" in str(h.get("command", "")) or "hook_relay.py" in str(h.get("commandWindows", ""))


def claude_hooks_block(token: str, hold_seconds: int) -> dict:
    base = f"http://127.0.0.1:{config.PORT}/hooks/claude"
    block: dict[str, list] = {}
    for ev in CLAUDE_STATUS_EVENTS:
        block[ev] = [{"hooks": [{"type": "http", "url": base, "timeout": 5, "headers": {"X-Buddy-Token": token}}]}]
    block["PermissionRequest"] = [{"hooks": [{"type": "http", "url": base, "timeout": PERMISSION_TIMEOUT,
                                              "headers": {"X-Buddy-Token": token}}]}]
    return block


def install_claude(hold_seconds: int = 60, settings_path: Path = CLAUDE_SETTINGS) -> str:
    data = _load(settings_path)
    backup = _backup(settings_path)
    hooks = _strip_buddy(data.get("hooks", {}), _claude_is_ours)
    for ev, groups in claude_hooks_block(security.TOKEN, hold_seconds).items():
        hooks.setdefault(ev, []).extend(groups)
    data["hooks"] = hooks
    _write(settings_path, data)
    return f"Claude Code hooks installed in {settings_path}" + (f" (backup: {backup.name})" if backup else "")


def uninstall_claude(settings_path: Path = CLAUDE_SETTINGS) -> str:
    if not settings_path.exists():
        return "No Claude Code settings file"
    data = _load(settings_path)
    _backup(settings_path)
    data["hooks"] = _strip_buddy(data.get("hooks", {}), _claude_is_ours)
    if not data["hooks"]:
        data.pop("hooks")
    _write(settings_path, data)
    return "Claude Code hooks removed"


def _python() -> str:
    # The core's own interpreter, so the relay runs whatever shell Codex uses.
    return sys.executable


def relay_cmd(agent: str, event: str) -> str:
    """Quote paths only when they contain spaces: a quoted program path breaks if the hook runs in PowerShell."""
    def q(p: str) -> str:
        return f'"{p}"' if " " in p else p
    return f"{q(_python())} {q(str(RELAY))} {agent} {event}"


def install_codex(hold_seconds: int = 60, hooks_path: Path = CODEX_HOOKS) -> str:
    if not hooks_path.parent.exists():
        return "Codex isn't set up on this laptop (no ~/.codex folder)"
    data = _load(hooks_path)
    backup = _backup(hooks_path)
    hooks = _strip_buddy(data.get("hooks", {}), _codex_is_ours)
    for ev in CODEX_EVENTS:
        cmd = relay_cmd("codex", ev)
        entry = {"type": "command", "command": cmd, "commandWindows": cmd,
                 "timeout": PERMISSION_TIMEOUT if ev == "PermissionRequest" else 5}
        hooks.setdefault(ev, []).append({"hooks": [entry]})
    data["hooks"] = hooks
    _write(hooks_path, data)
    return (f"Codex hooks installed in {hooks_path}" + (f" (backup: {backup.name})" if backup else "")
            + ". Codex will ask you once to trust the new hooks.")


def uninstall_codex(hooks_path: Path = CODEX_HOOKS) -> str:
    if not hooks_path.exists():
        return "No Codex hooks file"
    data = _load(hooks_path)
    _backup(hooks_path)
    data["hooks"] = _strip_buddy(data.get("hooks", {}), _codex_is_ours)
    _write(hooks_path, data)
    return "Codex hooks removed"


def install_antigravity(hold_seconds: int = 60, hooks_path: Path = ANTIGRAVITY_HOOKS) -> str:
    if not hooks_path.parent.parent.exists():
        return "Antigravity isn't set up on this laptop (no ~/.gemini folder)"
    data = _load(hooks_path)
    backup = _backup(hooks_path)

    def handler(ev: str, timeout: int) -> dict:
        return {"type": "command", "command": relay_cmd("antigravity", ev), "timeout": timeout}

    data[ANTIGRAVITY_KEY] = {
        "enabled": True,
        "SessionStart": [handler("SessionStart", 5)],
        "PreToolUse": [{"matcher": "*", "hooks": [handler("PreToolUse", PERMISSION_TIMEOUT)]}],
        "PostToolUse": [{"matcher": "*", "hooks": [handler("PostToolUse", 5)]}],
        "Stop": [handler("Stop", 5)],
    }
    _write(hooks_path, data)
    return (f"Antigravity hooks installed in {hooks_path}" + (f" (backup: {backup.name})" if backup else "")
            + ". You can see them under Settings > Customizations > Hooks.")


def uninstall_antigravity(hooks_path: Path = ANTIGRAVITY_HOOKS) -> str:
    if not hooks_path.exists():
        return "No Antigravity hooks file"
    data = _load(hooks_path)
    if ANTIGRAVITY_KEY in data:
        _backup(hooks_path)
        data.pop(ANTIGRAVITY_KEY)
        _write(hooks_path, data)
    return "Antigravity hooks removed"


CLAUDE_JSON = HOME / ".claude.json"
MCP_SCRIPT = Path(__file__).resolve().parent.parent / "mcp_server.py"


def _claude_cli() -> str:
    exe = shutil.which("claude")
    if not exe:
        raise RuntimeError("Claude Code's command-line tool isn't on PATH")
    return exe


def mcp_add_args(exe: str) -> list[str]:
    """`claude mcp add` for this core: the MCP server is told this core's data folder and port, so an installed
    Atlas (its own folder and port) and the dev Atlas each reach their own core."""
    return [exe, "mcp", "add", "--scope", "user", "-e", f"BUDDY_DATA_DIR={config.DATA_DIR}",
            "-e", f"BUDDY_PORT={config.PORT}", "buddy", "--", _python(), str(MCP_SCRIPT)]


def install_mcp(_hold: int = 0) -> str:
    """Give your Claude Code sessions Atlas's tools (user scope, so every project)."""
    import subprocess

    exe = _claude_cli()
    subprocess.run([exe, "mcp", "remove", "--scope", "user", "buddy"], capture_output=True, text=True, timeout=60)
    out = subprocess.run(mcp_add_args(exe), capture_output=True, text=True, timeout=60)
    if out.returncode != 0:
        raise RuntimeError(out.stderr.strip() or out.stdout.strip() or "claude mcp add failed")
    return "Atlas's tools are now available in Claude Code (new sessions)."


def uninstall_mcp() -> str:
    import subprocess

    out = subprocess.run([_claude_cli(), "mcp", "remove", "--scope", "user", "buddy"], capture_output=True, text=True,
                         timeout=60)
    return "Atlas's tools removed from Claude Code" if out.returncode == 0 else "Atlas wasn't added to Claude Code"


def _load_quiet(path: Path) -> dict:
    try:
        return _load(path)
    except Exception:
        return {}


def _mcp_installed() -> bool:
    try:
        return "buddy" in (_load(CLAUDE_JSON).get("mcpServers") or {})
    except Exception:
        return False


STATUSLINE = Path(__file__).with_name("statusline_relay.py")


def _statusline_original_path() -> Path:
    return config.DATA_DIR / "statusline_original.json"


def install_statusline(_hold: int = 0, settings_path: Path = CLAUDE_SETTINGS) -> str:
    data = _load(settings_path)
    current = data.get("statusLine") or {}
    if "statusline_relay.py" not in str(current.get("command", "")):
        backup = _backup(settings_path)
        config.ensure_dirs()
        _statusline_original_path().write_text(json.dumps(current), encoding="utf-8")
    else:
        backup = None
    data["statusLine"] = {**{k: v for k, v in current.items() if k != "command"}, "type": "command",
                          "command": relay_script_cmd(STATUSLINE)}
    _write(settings_path, data)
    return ("Plan usage will appear in the notch after Claude Code's next reply. Your status line looks the same."
            + (f" (backup: {backup.name})" if backup else ""))


def uninstall_statusline(settings_path: Path = CLAUDE_SETTINGS) -> str:
    data = _load(settings_path)
    if "statusline_relay.py" not in str((data.get("statusLine") or {}).get("command", "")):
        return "Atlas isn't wrapping your status line"
    _backup(settings_path)
    try:
        original = json.loads(_statusline_original_path().read_text(encoding="utf-8"))
    except Exception:
        original = {}
    if original:
        data["statusLine"] = original
    else:
        data.pop("statusLine", None)
    _write(settings_path, data)
    return "Your original status line is back"


def relay_script_cmd(script: Path) -> str:
    def q(p: str) -> str:
        return f'"{p}"' if " " in p else p
    return f"{q(_python())} {q(str(script))}"


def status() -> dict[str, bool]:
    def has(path: Path, is_ours) -> bool:
        try:
            for groups in _load(path).get("hooks", {}).values():
                for g in groups or []:
                    if any(is_ours(h) for h in g.get("hooks", [])):
                        return True
        except Exception:
            pass
        return False

    try:
        antigravity = ANTIGRAVITY_KEY in _load(ANTIGRAVITY_HOOKS)
    except Exception:
        antigravity = False
    return {"claude": has(CLAUDE_SETTINGS, _claude_is_ours), "codex": has(CODEX_HOOKS, _codex_is_ours),
            "codex_available": CODEX_HOOKS.parent.exists(),
            "antigravity": antigravity, "antigravity_available": (HOME / ".gemini").exists(),
            "mcp": _mcp_installed(),
            "statusline": "statusline_relay.py" in str((_load_quiet(CLAUDE_SETTINGS).get("statusLine") or {}).get("command", ""))}


if __name__ == "__main__":
    # python -m buddy.agents.installer install|uninstall claude|codex
    action, agent = (sys.argv[1:3] + ["", ""])[:2]
    fn = {("install", "claude"): install_claude, ("uninstall", "claude"): uninstall_claude,
          ("install", "codex"): install_codex, ("uninstall", "codex"): uninstall_codex,
          ("install", "antigravity"): install_antigravity,
          ("uninstall", "antigravity"): uninstall_antigravity}.get((action, agent))
    print(fn() if fn else "usage: python -m buddy.agents.installer install|uninstall claude|codex|antigravity")
