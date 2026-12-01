"""Live check of the Antigravity brain: a test core on its own port and data folder, the real agy,
the real MCP bridge, and fake laptop tools (nothing opens, nothing plays, nothing is clicked).

usage (uses your Antigravity plan, about 17 turns): cd core; uv run python tests/antigravity_live_check.py . [n] [requests.txt]
"""
import asyncio
import json
import os
import sys
import tempfile
import time

core = sys.argv[1]
N = int(sys.argv[2]) if len(sys.argv) > 2 else 15
os.environ["BUDDY_PORT"] = "47711"
os.environ["BUDDY_DATA_DIR"] = tempfile.mkdtemp(prefix="buddy-agy-")
os.environ.setdefault("BUDDY_MODELS_DIR", r"C:\Shashwat\Projects\personal-assistant\core\models")
sys.path.insert(0, core)

import logging  # noqa: E402

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(message)s",
                    filename=os.path.join(os.environ["BUDDY_DATA_DIR"], "live.log"))

import uvicorn  # noqa: E402

from buddy import config, db  # noqa: E402
from buddy.bus import bus  # noqa: E402

REQUESTS = [
    "what's the time",                       # local rules
    "what is the capital of australia",
    "open notepad",
    "mujhe ek chhota sa joke sunao",
    "and one more",                          # follow-up
    "weather in Pune today",                 # rules -> web answer
    "how many days are there in a leap year",
    "kal ka din kaisa rahega pune mein, barish hogi kya",
    "set a timer for 5 minutes",
    "who wrote the ramayana",
    "close notepad",
    "explain in one line what a black hole is",
    "yaar mera mood off hai, kuch accha bolo",
    "what did I just ask you to open",       # follow-up from memory of the conversation
    "convert 100 dollars to rupees roughly",
]

if len(sys.argv) > 3:
    REQUESTS = [l for l in open(sys.argv[3], encoding="utf-8").read().splitlines() if l.strip()]
calls: list[tuple[str, dict]] = []


def fake(name):
    async def f(**kw):
        calls.append((name, kw))
        return {"open_app": "Opened Notepad.", "close_app": "Closed Notepad.", "set_timer": "Timer set for 5 minutes."}.get(
            name, f"Done ({name}).")
    return f


async def main() -> None:
    db.connect()
    bus.loop = asyncio.get_running_loop()
    from buddy import media, memory, vision  # noqa: F401
    from buddy.api import app
    from buddy.router import antigravity
    from buddy.router.router import router
    from buddy.tools import TOOLS

    for n in ("open_app", "close_app", "focus_app", "open_website", "set_volume", "change_volume", "mute",
              "media_control", "spotify_play", "youtube_play", "type_text", "press_keys", "click", "type_into",
              "lock_screen", "set_timer", "run_command", "write_file", "delete_file", "move_file"):
        if n in TOOLS:
            TOOLS[n].func = fake(n)

    async def card(*a, **k):
        print("   CARD:", a[:2] if a else k, flush=True)
        return "deny"
    from buddy import confirm
    confirm.ask = card

    server = uvicorn.Server(uvicorn.Config(app, host=config.HOST, port=config.PORT, log_level="warning"))
    asyncio.create_task(server.serve())
    await asyncio.sleep(1.5)

    t0 = time.monotonic()
    st = await antigravity.brain.status(check=True)
    print(f"warm-up {time.monotonic() - t0:.1f}s  signed_in={st['signed_in']} plan={st['plan']} "
          f"model={st['model']}/{st['effort']} models={st['models']} err={st['error']!r}", flush=True)

    first: dict[str, float] = {}
    tiers: dict[str, str] = {}

    async def on(ev):
        if ev["type"] == "assistant.partial" and "t" not in first:
            first["t"] = time.monotonic()
        if ev["type"] == "assistant.tier":
            tiers["t"] = ev["payload"].get("tier")
        if ev["type"] == "assistant.reply":
            tiers["r"] = ev["payload"].get("tier")
        if ev["type"] == "assistant.step":
            print("   step:", ev["payload"], flush=True)
    bus.subscribe(on, {"assistant."})

    rows = []
    for text in REQUESTS[:N]:
        first.clear(); tiers.clear(); calls.clear()
        s = time.monotonic()
        try:
            reply = await asyncio.wait_for(router.handle(text, source="typed"), 120)
        except Exception as e:  # noqa: BLE001
            reply = f"EXC {e!r}"
        total = time.monotonic() - s
        fw = (first["t"] - s) if "t" in first else total
        tier = tiers.get("r") or tiers.get("t")
        rows.append((text, tier, round(fw, 2), round(total, 2), [c[0] for c in calls], reply))
        print(f"{fw:5.2f}s first / {total:5.2f}s total [{tier}] {text!r} -> {reply[:160]!r} tools={[c[0] for c in calls]}",
              flush=True)
    print(json.dumps(rows, ensure_ascii=False, indent=1))
    if os.environ.get("NOSTOP"):
        await antigravity.brain.close(); server.should_exit = True; await asyncio.sleep(0.5); return
    # Stop in the middle of a turn: the turn must end and the next answer still come.
    task = asyncio.create_task(router.handle("write me a 300 word story about a cat", source="typed"))
    await asyncio.sleep(3)
    router.stop_all()
    with __import__("contextlib").suppress(BaseException):
        await task
    s = time.monotonic()
    r = await router.handle("say ok", source="typed")
    print(f"after stop: {time.monotonic() - s:.2f}s -> {r!r}")
    await antigravity.brain.close()
    server.should_exit = True
    await asyncio.sleep(0.5)


asyncio.run(main())
