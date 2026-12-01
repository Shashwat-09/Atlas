"""Start Atlas's core:  uv run python -m buddy  [--no-voice] [--no-clipboard]"""

from __future__ import annotations

import argparse
import asyncio
import logging
import logging.handlers
import sys
import time

import uvicorn

from . import config, db
from .bus import bus


def setup_logging() -> None:
    config.ensure_dirs()
    fmt = logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s")
    root = logging.getLogger()
    root.setLevel(logging.INFO)
    fh = logging.handlers.RotatingFileHandler(config.LOG_PATH, maxBytes=2_000_000, backupCount=3, encoding="utf-8")
    fh.setFormatter(fmt)
    root.addHandler(fh)
    sh = logging.StreamHandler(sys.stdout)
    sh.setFormatter(fmt)
    root.addHandler(sh)
    logging.getLogger("httpx").setLevel(logging.WARNING)


EVENT_CHECK_SECONDS = 10


async def event_headsups(last_upcoming: list[int] | None = None) -> list[int]:
    """Shows calendar heads-ups that are due (and says the 15-minute one when replies are spoken).
    Sends the notch the event list again when one has ended. Returns the ids now upcoming."""
    from .api import STATE
    from .tools import events

    for ev, bit, title in await asyncio.to_thread(events.take_due_headsups):
        await bus.emit("notify", events.headsup_notice(ev, title))
        voice = STATE.get("voice")
        if voice and bit == db.HEADSUP_QUARTER and db.get_setting("voice.speak_replies"):
            voice.speaker.say(f"{title}: {ev['title']}.")
    upcoming = [e["id"] for e in db.event_upcoming(time.time())]
    if last_upcoming is not None and upcoming != last_upcoming:
        await bus.emit("notes.state", db.notes_state())
    return upcoming


ROUTINE_CHECK_SECONDS = 5


async def run_scheduled_routines() -> list[asyncio.Task]:
    """Starts the routines whose time has come (routines.py), each through the router like a request."""
    from . import routines
    from .router.router import router

    return await routines.run_due(router.handle)


async def scheduler() -> None:
    """Fires timers, due to-dos, calendar heads-ups and scheduled routines."""
    from .api import STATE

    tick, upcoming = 0, None
    while True:
        await asyncio.sleep(1)
        tick += 1
        if tick % EVENT_CHECK_SECONDS == 0:
            try:
                upcoming = await event_headsups(upcoming)
            except Exception:
                logging.getLogger("buddy").exception("calendar heads-ups failed")
        if tick % ROUTINE_CHECK_SECONDS == 0:
            try:
                await run_scheduled_routines()
            except Exception:
                logging.getLogger("buddy").exception("scheduled routines failed")
        try:
            timers, todos = db.due_items(time.time())
        except Exception:
            logging.getLogger("buddy").exception("scheduler failed")
            continue
        for t in timers:
            await bus.emit("notify", {"kind": "timer", "title": "Timer done", "body": t["label"]})
            voice = STATE.get("voice")
            if voice:
                voice.speaker.say(f"Time's up: {t['label']}" if t["label"] != "Timer" else "Your timer is done.")
        for t in todos:
            await bus.emit("notify", {"kind": "todo", "title": "To-do due", "body": t["text"]})
        if timers or todos:
            await bus.emit("notes.state", db.notes_state())


CLIP_EXPIRY_SECONDS = 300


async def clip_janitor() -> None:
    """Every few minutes, removes unstarred clips older than the keep time and refreshes the notch."""
    while True:
        await asyncio.sleep(CLIP_EXPIRY_SECONDS)
        try:
            # clip_expire sends the clients the new list itself when it removed anything,
            # including clips that went on a new copy or a search since the last run.
            await asyncio.to_thread(db.clip_expire)
        except Exception:
            logging.getLogger("buddy").exception("clipboard expiry failed")


async def main(args, sock=None) -> None:
    log = logging.getLogger("buddy")
    db.connect()
    from .voice import wake

    wake.migrate_settings()  # once: saved "Hey Buddy" wake phrases become "Hey Atlas"
    bus.loop = asyncio.get_running_loop()
    if db.recovered_from:
        # The database was damaged; Atlas kept it aside and carried on. Say so once the notch connects.
        msg = db.recovered_from

        async def tell() -> None:
            await asyncio.sleep(8)
            await bus.emit("notify", {"kind": "message", "title": "Atlas's data was damaged",
                                      "body": msg[:1].upper() + msg[1:]})
        asyncio.create_task(tell())
    # A backup now and every 6 hours: a damaged database can then be restored, not lost.
    asyncio.get_running_loop().run_in_executor(None, db.backup)

    async def backups() -> None:
        while True:
            await asyncio.sleep(6 * 3600)
            try:
                await asyncio.to_thread(db.backup)
            except Exception:
                log.exception("database backup failed")
    asyncio.create_task(backups())
    for f in db.clip_orphan_files(config.CLIP_IMG_DIR):  # images of items deleted last session
        f.unlink(missing_ok=True)
    from .voice.tts import adopt_female_default

    if adopt_female_default():
        # The owner picked af_heart themselves: keep it, and offer the new voice once.
        async def offer() -> None:
            await asyncio.sleep(10)
            await bus.emit("notify", {"kind": "message", "title": "A new voice for Atlas",
                                      "body": "Alpha, an Indian woman's voice, is the new default. You're keeping "
                                              "yours; you can try Alpha in Settings, Voice."})
        asyncio.create_task(offer())

    from . import media, memory, vision  # noqa: F401  (memory and vision register tools)
    from .api import STATE, app
    from .router.router import router

    if not args.no_clipboard:
        from .clipboard import ClipboardWatcher

        ClipboardWatcher().start()

    if not args.no_voice and db.get_setting("voice.enabled"):
        from .voice.pipeline import VoicePipeline

        try:
            vp = VoicePipeline(asyncio.get_running_loop(), router.handle)
            STATE["voice"] = vp
            await asyncio.to_thread(vp.start)
        except Exception:
            log.exception("voice failed to start; continuing without it")
        # Without a Groq key, speech is transcribed on this laptop: load that model now, not on first use.
        from . import security
        from .voice import stt

        if db.get_setting("voice.stt_provider") == "local" or not security.get_secret("groq_api_key"):
            asyncio.get_running_loop().run_in_executor(None, stt.warm_local)

    # With no free AI key (and Claude allowed for everyday requests), those go to quick Claude: open its
    # session now. When Claude is only for "ask Claude", nothing is sent to it until the user asks.
    from .router import llm
    from .router.router import claude_only_when_asked

    if db.get_setting("llm.claude_enabled") and not claude_only_when_asked() and not llm.available():
        from .router.claude import warm_quick

        asyncio.create_task(warm_quick())
    # Open the free AI's connection now, so the first request doesn't wait for it.
    asyncio.create_task(llm.warm())
    # The offline brain (Ollama on this laptop) and the internet check, every 30 seconds.
    asyncio.create_task(llm.watch_local())
    # Which sleep states this laptop has (read only), so a "sleep" card never waits on powercfg.
    from .tools import apps, power

    asyncio.get_running_loop().run_in_executor(None, power.warm)
    # The Start menu's apps, read in the background now, so "open spotify" never waits for PowerShell.
    apps.preload()
    # Start the brains ahead of the first request: ChatGPT (normal requests) and Antigravity (code). Each
    # opens its first thread or session now; one that isn't installed or signed in does nothing.
    from .router import antigravity, chatgpt

    asyncio.create_task(chatgpt.warm())
    asyncio.create_task(antigravity.warm())
    # Fill the remote-control status in the background so the first snapshot has it.
    from . import remote

    asyncio.get_running_loop().run_in_executor(None, remote.status)
    asyncio.create_task(scheduler())
    asyncio.create_task(clip_janitor())
    asyncio.create_task(media.watch())
    from . import memory_suggest

    asyncio.create_task(memory_suggest.watch())
    server = uvicorn.Server(uvicorn.Config(app, host=config.HOST, port=config.PORT, log_level="warning",
                                           ws_ping_interval=20, ws_ping_timeout=20))
    STATE["server"] = server  # so an update Atlas built for itself can stop the core once (agents/builder.py)
    log.info("Atlas core %s listening on http://%s:%s", __import__("buddy").__version__, config.HOST, config.PORT)
    gateway = asyncio.create_task(serve_gateway())
    try:
        # The socket bound at start (config.claim_port), so the port was this core's before the data moved.
        await server.serve(sockets=[sock] if sock is not None else None)
    finally:
        gateway.cancel()


class _QuietServer(uvicorn.Server):
    """The second server leaves Ctrl+C to the core's server (only one may own the signals)."""

    def capture_signals(self):  # type: ignore[override]
        import contextlib

        return contextlib.nullcontext()


async def serve_gateway() -> None:
    """The phone gateway on 127.0.0.1:GATEWAY_PORT (gateway.py). If its port is taken, Atlas runs
    on without the phone link and says so in the log."""
    log = logging.getLogger("buddy")
    from . import gateway

    gateway.start_push()
    gw = _QuietServer(uvicorn.Config(gateway.app, host=config.HOST, port=config.GATEWAY_PORT, log_level="warning",
                                     ws_ping_interval=20, ws_ping_timeout=20, ws_max_size=gateway.WS_MAX_MESSAGE,
                                     proxy_headers=False, server_header=False, limit_concurrency=200,
                                     h11_max_incomplete_event_size=64 * 1024))
    log.info("Phone gateway listening on http://%s:%s", config.HOST, config.GATEWAY_PORT)
    try:
        await gw.serve()
    except asyncio.CancelledError:
        gw.should_exit = True
        raise
    except BaseException:
        log.exception("the phone gateway stopped")


if __name__ == "__main__":
    p = argparse.ArgumentParser(prog="buddy")
    p.add_argument("--no-voice", action="store_true")
    p.add_argument("--no-clipboard", action="store_true")
    a = p.parse_args()
    # The port first: while another core runs (an older one, writing to the old Buddy folder), this one
    # neither moves the data nor starts (config.claim_port).
    try:
        core_socket = config.claim_port(config.HOST, config.PORT)
    except OSError as e:
        print(f"Atlas: port {config.PORT} is in use (another Atlas core is running?), so this one isn't starting "
              f"and the data folder wasn't touched: {e}", file=sys.stderr)
        sys.exit(1)
    # Before the log or the database opens anything in the data folder: the first start after the rename
    # copies the old Buddy folder into Atlas's (config.move_legacy_data).
    moved = config.move_legacy_data()
    setup_logging()
    if moved:
        logging.getLogger("buddy").info("data folder: %s", moved)
    asyncio.run(main(a, core_socket))
