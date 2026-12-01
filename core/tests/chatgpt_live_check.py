"""Live check of the brains through a running TEST core's websocket (typed requests, like the notch's box).

Start a test core first, on its own port and data folder, with no voice and no sound, e.g. (PowerShell):
  $env:BUDDY_PORT=47740; $env:BUDDY_GATEWAY_PORT=47741; $env:BUDDY_NO_SOUND=1
  $env:BUDDY_DATA_DIR="<a new temp folder>"; uv run python -m buddy --no-voice --no-clipboard
then: uv run python tests/chatgpt_live_check.py <data folder> 47740 "question one" "question two" ...

Each request uses the owner's real ChatGPT (or Antigravity) plan. For every request it prints the time to the
first words (the first assistant.partial, else the reply), the total time, the tier that answered and the reply.
The core's key is read from the data folder and never printed.
"""

import asyncio
import json
import sys
import time
from pathlib import Path

import websockets


async def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8")  # replies have ₹, em dashes and Devanagari
    data, port, requests = Path(sys.argv[1]), int(sys.argv[2]), sys.argv[3:]
    token = (data / "token").read_text(encoding="utf-8").strip()
    async with websockets.connect(f"ws://127.0.0.1:{port}/ws?token={token}&client=typed", max_size=None) as ws:
        await ws.recv()  # hello
        t0 = time.monotonic()
        await ws.send(json.dumps({"type": "brain.status", "id": "s1", "payload": {"check": True}}))
        while True:
            ev = json.loads(await ws.recv())
            if ev.get("type") == "reply" and ev.get("id") == "s1":
                st = ev["payload"]
                cx = st.get("chatgpt") or {}
                print(f"status in {time.monotonic() - t0:.1f}s: chatgpt installed={cx.get('installed')} "
                      f"signed_in={cx.get('signed_in')} plan={cx.get('plan')} using={cx.get('using')}/"
                      f"{cx.get('using_effort')} models={[m['id'] for m in cx.get('models') or []]} "
                      f"limit={cx.get('limit')} error={cx.get('error')!r}; antigravity signed_in={st.get('signed_in')} "
                      f"plan={st.get('plan')}; normal={st.get('normal')} code={st.get('code')}", flush=True)
                break
        rows = []
        for text in requests:
            s = time.monotonic()
            first = None
            tier = None
            steps = []
            await ws.send(json.dumps({"type": "command.text", "payload": {"text": text}}))
            reply = ""
            while True:
                try:
                    ev = json.loads(await asyncio.wait_for(ws.recv(), 240))
                except asyncio.TimeoutError:
                    reply = "TIMEOUT"
                    break
                kind, p = ev.get("type"), ev.get("payload") or {}
                if kind == "assistant.partial" and first is None:
                    first = time.monotonic() - s
                elif kind == "assistant.tier":
                    tier = p.get("tier")
                elif kind == "assistant.step":
                    steps.append(p.get("tool"))
                elif kind == "confirm.request":
                    steps.append(f"CARD:{p.get('title')}")
                elif kind == "assistant.reply" and p.get("request") == text:
                    reply, tier = p.get("text", ""), p.get("tier") or tier
                    break
            total = time.monotonic() - s
            first = total if first is None else first
            rows.append({"request": text, "tier": tier, "first": round(first, 2), "total": round(total, 2),
                         "steps": steps, "reply": reply})
            print(f"{first:5.2f}s first / {total:5.2f}s total [{tier}] {text!r} -> {reply[:220]!r} steps={steps}",
                  flush=True)
        print(json.dumps(rows, ensure_ascii=False, indent=1))


asyncio.run(main())
