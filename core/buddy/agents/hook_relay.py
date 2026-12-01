"""Command-hook relay for agents that only run commands (Codex, Antigravity).

Usage (set up by the installer):  python hook_relay.py <agent> [<event>]
Reads the hook JSON on stdin, forwards it to Atlas, prints Atlas's answer.
Standard library only, and it never blocks the agent if Atlas is not running.
"""

import json
import os
import sys
import urllib.request
from pathlib import Path

PORT = os.environ.get("BUDDY_PORT", "47600")
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))  # the core folder, for buddy.datadir (standard library only)
from buddy import datadir  # noqa: E402

TOKEN_PATH = datadir.resolve_for_reading() / "token"


def main() -> int:
    agent = sys.argv[1] if len(sys.argv) > 1 else "agent"
    event = sys.argv[2] if len(sys.argv) > 2 else ""
    raw = sys.stdin.read()
    try:
        payload = json.loads(raw or "{}")
    except json.JSONDecodeError:
        payload = {}
    out = {}
    try:
        token = TOKEN_PATH.read_text(encoding="utf-8").strip()
        url = f"http://127.0.0.1:{PORT}/hooks/{agent}" + (f"?event={event}" if event else "")
        req = urllib.request.Request(url, data=json.dumps(payload).encode(), method="POST",
                                     headers={"Content-Type": "application/json", "X-Buddy-Token": token})
        ev = event or payload.get("hook_event_name", "")
        # These can wait for your answer in the notch; everything else returns at once.
        is_perm = ev == "PermissionRequest" or (agent == "antigravity" and ev == "PreToolUse")
        with urllib.request.urlopen(req, timeout=620 if is_perm else 4) as r:
            out = json.loads(r.read().decode() or "{}")
    except Exception:
        out = {}
    # Antigravity requires a decision on these; "allow" defers to its own policy.
    if agent == "antigravity" and event in ("PreToolUse", "Stop") and "decision" not in out:
        out = {"decision": "allow"}
    sys.stdout.write(json.dumps(out))
    return 0


if __name__ == "__main__":
    sys.exit(main())
