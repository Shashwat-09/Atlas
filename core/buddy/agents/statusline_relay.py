"""Claude Code status line that also tells Atlas your plan usage.

Claude Code runs this with session JSON on stdin (including rate_limits for Max
plans). It forwards the usage numbers to Atlas, then prints your original status
line if you had one (run with the same input), or a short default line.
Standard library only; it never blocks Claude Code if Atlas isn't running.
"""

import json
import os
import subprocess
import sys
import urllib.request
from pathlib import Path

PORT = os.environ.get("BUDDY_PORT", "47600")
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))  # the core folder, for buddy.datadir (standard library only)
from buddy import datadir  # noqa: E402

DATA = datadir.resolve_for_reading()


def main() -> int:
    raw = sys.stdin.read()
    try:
        data = json.loads(raw or "{}")
    except json.JSONDecodeError:
        data = {}
    try:
        token = (DATA / "token").read_text(encoding="utf-8").strip()
        body = {"session_id": data.get("session_id"), "model": (data.get("model") or {}).get("display_name"),
                "rate_limits": data.get("rate_limits") or {},
                "context_used": (data.get("context_window") or {}).get("used_percentage")}
        req = urllib.request.Request(f"http://127.0.0.1:{PORT}/hooks/claude?event=StatusLine",
                                     data=json.dumps(body).encode(), method="POST",
                                     headers={"Content-Type": "application/json", "X-Buddy-Token": token})
        urllib.request.urlopen(req, timeout=1.5).read()
    except Exception:
        pass

    original = DATA / "statusline_original.json"
    try:
        cmd = json.loads(original.read_text(encoding="utf-8")).get("command")
    except Exception:
        cmd = None
    if cmd:
        out = subprocess.run(cmd, shell=True, input=raw, capture_output=True, text=True, timeout=10)
        sys.stdout.write(out.stdout)
        return 0
    model = (data.get("model") or {}).get("display_name") or "Claude"
    rl = data.get("rate_limits") or {}
    parts = [f"{k}: {round(v['used_percentage'])}%" for k, v in (("5h", rl.get("five_hour")), ("7d", rl.get("seven_day")))
             if isinstance(v, dict) and v.get("used_percentage") is not None]
    sys.stdout.write(f"[{model}]" + (f" | {' '.join(parts)}" if parts else "") + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
