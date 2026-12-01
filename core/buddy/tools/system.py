"""Volume, brightness, media keys, lock, screenshots."""

from __future__ import annotations

import ctypes
import time

import win32api
import win32con

from .. import config
from .registry import ToolError, tool

VK = {"play_pause": 0xB3, "next": 0xB0, "previous": 0xB1, "stop": 0xB2,
      "volume_up": 0xAF, "volume_down": 0xAE, "mute": 0xAD}


def _endpoint():
    import comtypes
    from pycaw.pycaw import AudioUtilities

    comtypes.CoInitialize()
    dev = AudioUtilities.GetSpeakers()
    return dev.EndpointVolume


@tool("set_volume", "Set the system volume to a percentage (0-100).",
      {"percent": {"type": "integer", "minimum": 0, "maximum": 100}}, ["percent"])
def set_volume(percent: int) -> str:
    vol = _endpoint()
    vol.SetMute(0, None)
    vol.SetMasterVolumeLevelScalar(max(0, min(100, int(percent))) / 100, None)
    return f"Volume set to {int(percent)}%"


@tool("change_volume", "Raise or lower the volume by a number of percentage points (negative to lower).",
      {"delta": {"type": "integer"}}, ["delta"])
def change_volume(delta: int) -> str:
    vol = _endpoint()
    now = round(vol.GetMasterVolumeLevelScalar() * 100)
    return set_volume(max(0, min(100, now + int(delta))))


@tool("mute", "Mute or unmute the system sound.", {"on": {"type": "boolean"}}, ["on"])
def mute(on: bool) -> str:
    _endpoint().SetMute(1 if on else 0, None)
    return "Muted" if on else "Unmuted"


@tool("get_volume", "Read the current volume.")
def get_volume() -> str:
    vol = _endpoint()
    return f"Volume is {round(vol.GetMasterVolumeLevelScalar() * 100)}%{' (muted)' if vol.GetMute() else ''}"


@tool("set_brightness", "Set screen brightness (0-100).",
      {"percent": {"type": "integer", "minimum": 0, "maximum": 100}}, ["percent"])
def set_brightness(percent: int) -> str:
    import screen_brightness_control as sbc

    try:
        sbc.set_brightness(int(percent))
    except Exception as e:
        raise ToolError(f"this display doesn't allow brightness control ({e})")
    return f"Brightness set to {int(percent)}%"


@tool("change_brightness", "Raise or lower the screen brightness by a number of percentage points (negative to lower).",
      {"delta": {"type": "integer"}}, ["delta"])
def change_brightness(delta: int) -> str:
    import screen_brightness_control as sbc

    try:
        now = sbc.get_brightness()
        now = int(now[0] if isinstance(now, (list, tuple)) else now)
    except Exception as e:
        raise ToolError(f"this display doesn't allow brightness control ({e})")
    return set_brightness(max(5, min(100, now + int(delta))))


@tool("media_control", "Control media playback (Spotify, YouTube, any player).",
      {"action": {"type": "string", "enum": ["pause", "play", "next", "previous", "stop", "play_pause"]}}, ["action"])
async def media_control(action: str) -> str:
    # The media key only toggles: "pause" would start music that is already paused.
    if action in ("pause", "play"):
        from .. import media

        done = await media.set_playing(action == "play")
        if done is not None:
            return done
        action = "play_pause"
    code = VK.get(action)
    if code is None:
        raise ToolError(f"unknown media action {action}")
    win32api.keybd_event(code, 0, 0, 0)
    win32api.keybd_event(code, 0, win32con.KEYEVENTF_KEYUP, 0)
    return {"play_pause": "Toggled play/pause", "next": "Next track", "previous": "Previous track", "stop": "Stopped"}[action]


@tool("lock_screen", "Lock the computer.")
def lock_screen() -> str:
    ctypes.windll.user32.LockWorkStation()
    return "Locked"


@tool("take_screenshot", "Save a screenshot of the whole screen and return its file path.")
def take_screenshot() -> str:
    import mss
    import mss.tools

    config.ensure_dirs()
    path = config.CAPTURE_DIR / f"screen-{time.strftime('%Y%m%d-%H%M%S')}.png"
    with mss.mss() as s:
        shot = s.grab(s.monitors[1])
        mss.tools.to_png(shot.rgb, shot.size, output=str(path))
    return str(path)


@tool("current_time", "Get the current date and time.")
def current_time() -> str:
    return time.strftime("%A %d %B %Y, %I:%M %p")


@tool("set_up_remote_control",
      "Help the user control this laptop's screen from their phone or another computer, from anywhere "
      "(Chrome Remote Desktop). Opens the setup page on the laptop, or says it's ready if it already is.")
def set_up_remote_control() -> str:
    from .. import remote

    st = remote.status()
    if st["ready"]:
        return remote.phone_tip(st)
    return remote.open_setup()["message"]
