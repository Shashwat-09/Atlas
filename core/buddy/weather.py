"""The weather for the notch's glance: wttr.in, the same free source the web answers use (tools/research.py),
no key and no paid API. Asked only when the notch's panel opens, and kept for 30 minutes.

The place: the user's remembered city ("I live in Pune"), else wttr.in's guess from this laptop's address.
"""

from __future__ import annotations

import asyncio
import json
import logging
import time
import urllib.parse

from .tools import research

log = logging.getLogger("buddy.weather")

FRESH_S = 30 * 60        # asked again after this
KEEP_S = 6 * 3600        # an older answer is still shown (marked by its time) when wttr.in can't be reached
RETRY_S = 5 * 60         # after a failure, wait this long before asking again

_cache: dict = {"data": None, "at": 0.0, "failed_at": 0.0, "place": None}
_lock = asyncio.Lock()


def parse(raw: str, place: str = "") -> dict | None:
    """wttr.in's j1 JSON -> what the notch shows. None when it isn't what we expect."""
    try:
        data = json.loads(raw)
        now = data["current_condition"][0]
        area = (data.get("nearest_area") or [{}])[0]
        name = (area.get("areaName") or [{}])[0].get("value", "") or place
        today = (data.get("weather") or [{}])[0]
        rain = max((int(h.get("chanceofrain", 0) or 0) for h in today.get("hourly", [])), default=0)
        return {
            "temp_c": int(now["temp_C"]),
            "feels_c": int(now["FeelsLikeC"]),
            "desc": str(now["weatherDesc"][0]["value"]).strip(),
            "code": int(now.get("weatherCode") or 0),
            "high_c": int(today["maxtempC"]) if "maxtempC" in today else None,
            "low_c": int(today["mintempC"]) if "mintempC" in today else None,
            "rain_pct": rain,
            "place": name,
        }
    except (ValueError, KeyError, IndexError, TypeError):
        return None


async def now(force: bool = False) -> dict | None:
    """The current weather (cached). None when it has never been reached."""
    async with _lock:
        t = time.time()
        place = research.home_place()
        same_place = _cache["place"] == place
        fresh = _cache["data"] and same_place and t - _cache["at"] < FRESH_S
        if fresh and not force:
            return {**_cache["data"], "at": _cache["at"]}
        if t - _cache["failed_at"] < RETRY_S and not force:
            return _stale(t, same_place)
        where = urllib.parse.quote(place) if place else ""
        got = None
        try:
            async with research._client() as client:
                got = await research._get(client, f"https://wttr.in/{where}?format=j1", kinds=("json", "text/plain"))
        except Exception:
            log.debug("weather fetch failed", exc_info=True)
        data = parse(got[1], place) if got else None
        if not data:
            _cache["failed_at"] = t
            return _stale(t, same_place)
        _cache.update(data=data, at=t, failed_at=0.0, place=place)
        return {**data, "at": t}


def _stale(t: float, same_place: bool) -> dict | None:
    if _cache["data"] and same_place and t - _cache["at"] < KEEP_S:
        return {**_cache["data"], "at": _cache["at"]}
    return None
