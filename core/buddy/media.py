"""Now playing: whatever app holds Windows' media session (Spotify, YouTube in Chrome, ...).

Polls the system media session every 2 seconds and announces changes as
`media.state`. Uses WinRT; if those packages are missing, it quietly does nothing.
"""

from __future__ import annotations

import asyncio
import logging

from .bus import bus

log = logging.getLogger("buddy.media")

PLAYING = 4  # GlobalSystemMediaTransportControlsSessionPlaybackStatus.PLAYING


async def _read() -> dict | None:
    from winrt.windows.media.control import GlobalSystemMediaTransportControlsSessionManager as Manager

    mgr = await Manager.request_async()
    session = mgr.get_current_session()
    if session is None:
        return None
    props = await session.try_get_media_properties_async()
    info = session.get_playback_info()
    app = (session.source_app_user_model_id or "").split("!")[0].split("\\")[-1].removesuffix(".exe")
    return {
        "title": props.title or "",
        "artist": props.artist or "",
        "app": app,
        "playing": int(info.playback_status) == PLAYING,
    }


async def app_state(app: str) -> dict | None:
    """What one app ("spotify") is playing, even when another app holds the current media session."""
    try:
        from winrt.windows.media.control import GlobalSystemMediaTransportControlsSessionManager as Manager

        for session in (await Manager.request_async()).get_sessions():
            if app in (session.source_app_user_model_id or "").lower():
                props = await session.try_get_media_properties_async()
                return {"title": props.title or "", "artist": props.artist or "", "app": app,
                        "playing": int(session.get_playback_info().playback_status) == PLAYING}
    except Exception as e:
        log.debug("no media session for %s: %s", app, e)
    return None


async def set_playing(play: bool) -> str | None:
    """Pause whatever is playing, or resume the current player. None when Windows can't say (use the media key)."""
    try:
        from winrt.windows.media.control import GlobalSystemMediaTransportControlsSessionManager as Manager

        mgr = await Manager.request_async()
        sessions = list(mgr.get_sessions())
        if not sessions:
            return None
        playing = [s for s in sessions if int(s.get_playback_info().playback_status) == PLAYING]
        if play:
            if playing:
                return "It's already playing"
            current = mgr.get_current_session() or sessions[0]
            return "Playing" if await current.try_play_async() else None
        if not playing:
            return "Nothing is playing"
        return "Paused" if all([await s.try_pause_async() for s in playing]) else None
    except Exception as e:
        log.debug("media session control failed: %s", e)
        return None


async def watch() -> None:
    global current
    try:
        import winrt.windows.media.control  # noqa: F401
    except ImportError:
        log.info("now-playing unavailable (winrt packages not installed)")
        return
    last = None
    failures = 0
    while True:
        try:
            state = await _read()
            failures = 0
        except Exception as e:
            failures += 1
            if failures in (1, 30):
                log.warning("media session read failed: %s", e)
            state = None
        if state != last:
            last = current = state
            await bus.emit("media.state", {"media": state})
        await asyncio.sleep(2 if failures < 5 else 15)


current: dict | None = None
