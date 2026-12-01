"""Voice-loop check with synthesized speech: pauses after the wake word, chime bleed, room noise.

Run by hand (about a minute, Windows only):  uv run python tests/voice_loop_check.py [rounds]
It feeds Windows TTS audio through the real pipeline with the microphone replaced, in real time.
"""
import asyncio
import logging
import os
import sys
import tempfile
import wave

os.environ["BUDDY_DATA_DIR"] = tempfile.mkdtemp(prefix="buddy-voicecheck-")
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))

import numpy as np  # noqa: E402
import pythoncom  # noqa: E402
import sounddevice  # noqa: E402
import win32com.client  # noqa: E402


class FakeStream:
    def __init__(self, *a, **k): pass
    def start(self): pass
    def stop(self): pass
    def close(self): pass


sounddevice.InputStream = FakeStream

from buddy import db  # noqa: E402
from buddy.bus import bus  # noqa: E402

SR = 16000
rng = np.random.default_rng(1)


def synth(text: str, voice_index: int = 0) -> np.ndarray:
    """Speak text with a Windows voice into 16 kHz mono samples."""
    pythoncom.CoInitialize()
    path = os.path.join(tempfile.gettempdir(), "buddy-voicecheck.wav")
    stream = win32com.client.Dispatch("SAPI.SpFileStream")
    fmt = win32com.client.Dispatch("SAPI.SpAudioFormat")
    fmt.Type = 18  # SAFT16kHz16BitMono
    stream.Format = fmt
    stream.Open(path, 3)
    v = win32com.client.Dispatch("SAPI.SpVoice")
    voices = v.GetVoices()
    v.Voice = voices.Item(voice_index % voices.Count)
    v.AudioOutputStream = stream
    v.Speak(text)
    stream.Close()
    with wave.open(path) as w:
        pcm = np.frombuffer(w.readframes(w.getnframes()), dtype=np.int16)
    return pcm.astype(np.float32) / 32768 * 0.5


def silence(s):
    return np.zeros(int(s * SR), dtype=np.float32)


def chime():
    t = np.arange(int(0.35 * SR)) / SR
    tone = np.concatenate([np.sin(2 * np.pi * 880 * t[: len(t) // 2]), np.sin(2 * np.pi * 1318.5 * t[len(t) // 2:])])
    return (0.25 * tone * np.exp(-6 * t)).astype(np.float32)


CASES = [
    ("pause 1.8 s after wake", lambda: [silence(1), synth("Hey Atlas"), silence(1.8), synth("open YouTube"), silence(2.5)], "youtube"),
    ("pause + chime bleed", lambda: [silence(1), synth("Hey Atlas"), chime(), silence(1.2), synth("what time is it"), silence(2.5)], "time"),
    ("one breath", lambda: [silence(1), synth("Hey Atlas, mute the sound"), silence(2.5)], "mute"),
    ("long pause 3.5 s", lambda: [silence(1), synth("Hey Atlas", 1), silence(3.5), synth("next song", 1), silence(2.5)], "song"),
    ("no wake word", lambda: [silence(1), synth("open YouTube for me"), silence(3)], None),
    ("single word Atlas", lambda: [silence(1), synth("Atlas, what time is it"), silence(2.5)], "time"),
    # Already in the follow-up window (no wake word needed), but the user says it anyway, then pauses.
    ("follow-up + wake + pause", lambda: [silence(0.5), synth("Hey Atlas"), silence(2.2), synth("what time is it"), silence(2.5)],
     "time", "followup"),
]


async def main(rounds: int):
    from buddy.voice import stt
    from buddy.voice.pipeline import VoicePipeline

    db.connect()
    db.set_setting("voice.speak_replies", False)
    db.set_setting("voice.follow_up_seconds", 0)
    db.set_setting("voice.single_word_buddy", True)
    db.set_setting("sounds.enabled", False)  # no chime from the speakers while it runs
    loop = asyncio.get_running_loop()
    bus.loop = loop
    heard = []

    async def handle(text, source):
        heard.append(text)
        return "ok"

    await asyncio.to_thread(stt.warm_local)
    vp = VoicePipeline(loop, handle)
    await asyncio.to_thread(vp.start)
    seen = {"blocks": 0, "states": set()}
    real_accept = vp.wake.accept

    def counting_accept(block):
        seen["blocks"] += 1
        return real_accept(block)

    vp.wake.accept = counting_accept
    ok = total = 0
    for r in range(rounds):
        for name, parts, expect, *start in CASES:
            heard.clear()
            if start:
                vp._command_window = 6
                vp._set_state(start[0])
            seen["blocks"] = 0
            x = np.concatenate(parts())
            x = x + rng.normal(0, 0.003, x.shape).astype(np.float32)
            for s in range(0, len(x), 512):
                vp.q.put(x[s:s + 512].astype(np.float32))
                seen["states"].add(f"{vp.state}{'/busy' if vp._busy else ''}")
                await asyncio.sleep(0.032)
            for _ in range(60):
                if heard or (expect is None and not vp._busy and vp.state == "idle"):
                    break
                await asyncio.sleep(0.1)
            good = (expect is None and not heard) or bool(expect and heard and expect in heard[0].lower())
            ok += good
            total += 1
            print(f"{'PASS' if good else 'FAIL'}  round {r + 1}  {name:24s} heard={heard}  "
                  f"[wake fed {seen['blocks']}/{len(x) // 512} blocks; states {sorted(seen['states'])}]", flush=True)
            seen["states"] = set()
            while vp._busy or vp.state not in ("idle", "followup"):
                await asyncio.sleep(0.1)
            await asyncio.sleep(0.5)
    print(f"{ok}/{total} passed")
    vp.stop()


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s: %(message)s",
                        handlers=[logging.StreamHandler(sys.stdout)])
    for noisy in ("httpx", "httpx2", "faster_whisper"):
        logging.getLogger(noisy).setLevel(logging.WARNING)
    asyncio.run(main(int(sys.argv[1]) if len(sys.argv) > 1 else 1))
