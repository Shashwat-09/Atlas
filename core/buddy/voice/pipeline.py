"""The voice loop:  mic -> wake word -> record until silence -> STT -> router -> speak.

States (announced as voice.state): off, idle (waiting for the wake word),
listening, thinking, speaking, followup (listening for a reply without the
wake word for a few seconds).

Audio is processed on a worker thread; anything async (STT, router) is handed
to the main event loop. A 1.5 s pre-roll is kept so "Hey Atlas open YouTube"
said in one breath still captures the command.
"""

from __future__ import annotations

import asyncio
import collections
import logging
import queue
import re
import threading
import time

import numpy as np

from .. import db, models
from ..wakenames import ATLAS_SPELLINGS, ATLAS_SPLIT_PATTERN, BUDDY_OPENING, BUDDY_SPELLINGS, GREETINGS
from ..bus import bus
from . import bargein, earcon, speaker
from .level import Leveller
from .stt import read_partial, transcribe
from .tts import Speaker

log = logging.getLogger("buddy.voice")

RATE = 16000
BLOCK = 512  # 32 ms: the Silero VAD window
PREROLL_S = 1.5
END_SILENCE_S = 0.9      # a natural pause mid-command shouldn't cut it off
END_SILENCE_DONE_S = 0.55  # enough when the words so far are a whole command Atlas knows
EARLY_STT_S = 0.2        # start transcribing this long into a pause, so the words are ready when it ends
MAX_UTTERANCE_S = 15
NO_SPEECH_TIMEOUT_S = 6  # time to start the command after "Hey Atlas"
MIC_STALL_S = 2.5        # no audio this long means the microphone was taken away
SILENCE_PEAK = 1e-4      # below this the "audio" is digital silence: no room noise at all
SILENT_MIC_S = 20        # this long with nothing above SILENCE_PEAK: tell the user the mic is muted
WAKE_REFRESH_S = 600     # start a fresh wake-word stream this often (in a quiet moment)
SLEEP_GAP_S = 20         # the watchdog's 1 s loop took this long: the laptop was asleep
COMMAND_WINDOW_S = 6     # after a bare "Hey Atlas", how long to wait for the command
# Ignore 'speech' this soon after the wake word: the "listen" chime plays into the open microphone. Its length,
# plus output latency and the VAD's own hangover (about 0.25 s), measured with Silero on the real chime.
WAKE_GRACE_S = max(0.5, round(earcon.LISTEN_S + 0.45, 2))
# When the grace ends with no speech heard, the VAD starts afresh, so the chime's echo (a slow speaker or
# Bluetooth) and the VAD's hangover after it can't count as the start of the command.
WAKE_IN_FOLLOWUP_S = 3   # a follow-up recording that opens with "Hey Atlas" becomes a wake
LISTEN_REQUEST_TTL_S = 2  # a listen-shortcut press the voice thread hasn't seen by then is dropped
MIC_RECHECK_S = 5        # while the mic is silent, re-read Windows' mute state this often
PTT_MAX_S = 120          # a held key longer than this is a key-up that got lost
STUCK_S = 1.5            # a state with nothing behind it (thinking, with no request) is put right after this
BARGE_PREROLL_S = 0.5    # talking over Atlas: the recording starts this far back, so the first word is whole
BARGE_SETTING_S = 1.0    # how often the barge-in setting is read again (in audio time)
LIVE_EVERY_S = 0.6       # live words: read what was said so far this often while recording
LIVE_PAUSE_S = 0.05      # ... only while the voice goes on (a block or so), so a live read is over before the final one starts

MIC_SILENT_MSG = ("Atlas's microphone hears nothing at all. Check it isn't muted (mute key or "
                  "Windows Sound settings) and that the right microphone is the default.")
MIC_MUTED_MSG = "Your microphone is muted in Windows. Press the mic mute key or Win+Alt+K to unmute it."
MIC_ZERO_MSG = ("Your microphone volume is at 0% in Windows. Turn it up in Sound settings "
                "(Input, Volume).")


def windows_mic_state() -> tuple[bool, float] | None:
    """(muted, level 0..1) of Windows' default recording device, or None if it can't be read.

    Windows' own mute (the mic key, Win+Alt+K, Sound settings) leaves the stream running but
    delivers pure silence, which looks exactly like a dead microphone. Reading the endpoint
    tells the two apart. It reads the default device, which is what Atlas records from unless
    a specific input device is chosen in its settings."""
    try:
        import comtypes
        from comtypes import CLSCTX_ALL
        from pycaw.pycaw import AudioUtilities, IAudioEndpointVolume

        comtypes.CoInitialize()
        mic = AudioUtilities.GetMicrophone()
        if mic is None:
            return None
        vol = mic.Activate(IAudioEndpointVolume._iid_, CLSCTX_ALL, None).QueryInterface(IAudioEndpointVolume)
        return bool(vol.GetMute()), float(vol.GetMasterVolumeLevelScalar())
    except Exception:
        # Reading the mute state is a nicety: it must never break voice.
        log.debug("couldn't read the Windows microphone state", exc_info=True)
        return None


def silent_mic_message(state: tuple[bool, float] | None) -> str:
    """What to tell the user when the microphone delivers only silence."""
    if state is not None:
        muted, level = state
        if muted:
            return MIC_MUTED_MSG
        if level < 0.005:
            return MIC_ZERO_MSG
    return MIC_SILENT_MSG


class VoicePipeline:
    def __init__(self, loop: asyncio.AbstractEventLoop, handle_text) -> None:
        self.loop = loop
        self.handle_text = handle_text  # async (text, source) -> reply
        self.q: queue.Queue[np.ndarray | None] = queue.Queue(maxsize=400)
        self.state = "off"
        self.muted = False
        self.ptt = False
        self.stream = None
        self.thread: threading.Thread | None = None
        self.running = False
        self.speaker = Speaker(on_state=self._on_speaking)
        self.speaker.start()
        self.wake = None
        self.vad = None
        self._busy = False
        self._last_wake: str | None = None
        self._last_audio = time.monotonic()
        self._opened_at = time.monotonic()
        self._last_sound = time.monotonic()
        self._minute_peak = 0.0
        self.level = 0.0  # recent peak input level, 0..1
        self._wake_refresh = False  # set by other threads; the voice thread acts on it
        self._wake_rebuild = False
        self._command_window = 0.0
        self.ptt_mode = "command"
        self.level_up = Leveller()  # quiet speech at a normal level, for the spotter and the VAD only
        self._lock = threading.RLock()  # the voice thread, the event loop and the speaker all change what follows
        self._closed = False  # switched off: the state stays "off" whatever still ends
        self._drop_rec = False  # Stop or mute: the voice thread drops the recording
        self._recording = False
        self._gen = 0      # raised by every Stop; what was said before it is not acted on
        self._rec_gen = 0  # its value when the current recording started
        self._live: list[asyncio.Task] = []  # the voice requests being read or answered, oldest first
        self._waiting: list[int] = []  # handed to the event loop but not begun there (their _gen)
        self._held: str | None = None  # an answer that came while something else was being said
        self._followup_fresh = False  # a new follow-up window opened; the voice thread starts its clock
        self._early: _EarlyText | None = None
        # --- live words and "only my voice" (recording and wake parts)
        self._words = _LiveWords()  # what has been said so far, on screen while recording
        # "Only my voice" checks every recording begun by a voice: the wake word (at rest, or while Atlas thinks or
        # talks), talking over Atlas and follow-ups. Not push to talk or the listen shortcut: a key at the laptop.
        self._rec_check = False
        # A bare "Hey Atlas" too short to tell whose voice it was: kept, and judged with the command that follows.
        self._voice_carry: np.ndarray | None = None
        self._cut = ""      # what a wake word or talking over Atlas left unsaid (said after all if it wasn't the owner)
        self._rec_cut = ""  # ... for the current recording
        self._capture: _Capture | None = None  # Settings is recording a voiceprint phrase from this stream
        # ---
        self._listen_req = 0.0  # when the listen shortcut was pressed; the voice thread acts on it
        self.mic_state = windows_mic_state  # swapped for a fake in tests
        self.error: str | None = None
        # Talking over Atlas (bargein.py): the detector, whether it watches the answer playing now, the
        # setting as last read, and (what was being said, what was left unsaid) for the recording it started.
        self.barge: bargein.BargeIn | None = None
        self._barge_armed = False
        self._barge_on: tuple[float, bool] = (-1e9, True)
        self._barge: tuple[str, str] | None = None
        self._rec_barge: tuple[str, str] | None = None

    # ---------- lifecycle ----------

    def start(self) -> None:
        if not models.voice_ready():  # the natural voice is optional: Windows speaks without it
            self.error = "voice models not downloaded (run: uv run python -m buddy.models)"
            log.warning(self.error)
            self._set_state("off")
            return
        import sherpa_onnx
        import sounddevice as sd

        from .wake import WakeWord

        self.wake = WakeWord()
        cfg = sherpa_onnx.VadModelConfig()
        cfg.silero_vad.model = str(models.vad_path())
        cfg.silero_vad.threshold = 0.5
        cfg.silero_vad.min_silence_duration = 0.25
        cfg.silero_vad.min_speech_duration = 0.15
        cfg.sample_rate = RATE
        cfg.num_threads = 1  # one thread: a thread pool here spins whole CPU cores while idle
        self.vad = sherpa_onnx.VoiceActivityDetector(cfg, buffer_size_in_seconds=30)
        self.running = True
        self._closed = False
        self._words.warm = True  # live words may load the local speech model
        self.thread = threading.Thread(target=self._worker, daemon=True, name="voice")
        self.thread.start()
        try:
            self._open_stream()
            self.error = None
            self._set_state("idle")
        except Exception as e:
            self.error = f"microphone unavailable: {e}"
            log.exception("mic open failed")
            self._set_state("off")
        threading.Thread(target=self._mic_watchdog, daemon=True, name="mic-watchdog").start()

    def _open_stream(self, refresh_devices: bool = False) -> None:
        import sounddevice as sd

        old, self.stream = self.stream, None
        if old is not None:
            try:
                old.abort()
                old.close()
            except Exception:
                pass
        if refresh_devices:
            # PortAudio lists devices once, when it starts: restart it to see today's default mic.
            try:
                sd._terminate()
                sd._initialize()
            except Exception:
                log.exception("couldn't refresh the audio device list")
        self._opened_at = time.monotonic()  # stall timer restarts, but "back" needs real audio
        stream = sd.InputStream(samplerate=RATE, channels=1, dtype="float32", blocksize=BLOCK,
                                device=db.get_setting("voice.input_device"), callback=self._on_audio)
        stream.start()
        self.stream = stream
        dev = getattr(stream, "device", None)
        try:
            name = sd.query_devices(dev)["name"]
        except Exception:
            name = str(dev)
        log.info("microphone open: %s", name)

    def _mic_watchdog(self) -> None:
        """When another app takes the microphone (a dictation app, a call), Windows stops
        delivering audio to Atlas's stream and it never resumes on its own. If no audio
        has arrived for a few seconds, reopen the microphone, and keep trying until it
        works again."""
        lost = False
        silent = False
        last_mic_check = 0.0
        last_report = time.monotonic()
        last_tick = time.monotonic()
        while self.running:
            time.sleep(1.0)
            if not self.running:
                break
            now = time.monotonic()
            # After sleep the default microphone may be a different device (a headset came or
            # went), and the old stream can keep running on the wrong one: start over.
            if now - last_tick > SLEEP_GAP_S:
                log.info("the laptop was asleep for %.0f s; reopening the microphone", now - last_tick)
                try:
                    self._open_stream(refresh_devices=True)
                except Exception as e:
                    log.info("microphone unavailable after sleep: %s", e)
                self._wake_refresh = True
            last_tick = now
            # Once a minute, note how loud the loudest sound was: the log then shows whether the
            # microphone hears the room at all when the wake word "doesn't work".
            if now - last_report >= 60:
                peak, self._minute_peak = self._minute_peak, 0.0
                db_fs = 20 * np.log10(peak) if peak > 0 else -120
                log.info("mic: loudest sound in the last minute %.0f dBFS", db_fs)
                last_report = now
            # Audio arriving but all zeros: the microphone is muted, switched off by a hardware
            # key, or another app is feeding silence. Say so instead of looking like it works.
            if not self.muted and not lost:
                mute_for = now - max(self._last_sound, self._opened_at)
                if mute_for > SILENT_MIC_S and not silent:
                    silent = True
                    last_mic_check = now
                    log.warning("the microphone has sent only silence for %.0f s", mute_for)
                    self.error = self.silent_mic_error()
                    log.info("telling the user: %s", self.error)
                    self._set_state(self.state, force=True)
                elif silent and mute_for > SILENT_MIC_S and now - last_mic_check >= MIC_RECHECK_S:
                    # Still silent: the user may have unmuted but left the level at 0, or the
                    # other way round. Keep the advice matching what Windows says now.
                    last_mic_check = now
                    msg = self.silent_mic_error()
                    if msg != self.error:
                        log.info("the silent microphone's cause changed: %s", msg)
                        self.error = msg
                        self._set_state(self.state, force=True)
                elif mute_for < SILENT_MIC_S and silent:
                    silent = False
                    log.info("the microphone hears sound again")
                    self.error = None
                    self._set_state(self.state, force=True)
            heard_since_open = self._last_audio >= self._opened_at
            silent_for = time.monotonic() - max(self._last_audio, self._opened_at)
            if silent_for < MIC_STALL_S:
                if lost and heard_since_open:
                    lost = False
                    self.error = None
                    log.info("microphone is back")
                    self._rest(force=True)
                continue
            if not lost:
                lost = True
                log.warning("no audio from the microphone for %.0f s (another app may be using it); reopening", silent_for)
                self.error = "The microphone is in use by another app. Atlas will reconnect when it's free."
                self._set_state(self.state, force=True)
            try:
                self._open_stream()
            except Exception as e:
                log.info("microphone still unavailable: %s", e)

    def silent_mic_error(self) -> str:
        state = None
        try:
            state = self.mic_state()
        except Exception:
            log.debug("mic state check failed", exc_info=True)
        if state is not None:
            log.debug("Windows microphone: muted=%s, level=%.0f%%", state[0], state[1] * 100)
        return silent_mic_message(state)

    def stop(self) -> None:
        self.running = False
        self._closed = True
        if self.stream is not None:
            self.stream.stop()
            self.stream.close()
            self.stream = None
        self.q.put(None)
        self._set_state("off")

    def reload_wake(self) -> None:
        """Wake phrases or sensitivity changed in settings: rebuild the spotter (on the voice thread)."""
        self._wake_rebuild = True

    def set_muted(self, muted: bool) -> None:
        with self._lock:
            self.muted = muted
            if muted:
                # No audio flows while muted, so a recording left open would go on after unmuting,
                # with the words from before and after in one.
                self._drop_rec = True
                self._recording = False
                self._listen_req = 0.0
                self._held = None
                self._set_state("muted")
            else:
                self._rest()
        if muted:
            self.speaker.stop()

    # ---------- callbacks ----------

    def _on_audio(self, indata, frames, t, status) -> None:
        now = time.monotonic()
        self._last_audio = now  # the watchdog's heartbeat, even while muted
        peak = float(np.abs(indata).max()) if len(indata) else 0.0
        self.level = max(peak, self.level * 0.97)  # meter for the notch: falls off over about a second
        self._minute_peak = max(self._minute_peak, peak)
        if peak > SILENCE_PEAK:
            self._last_sound = now
        if self.muted:
            return
        try:
            self.q.put_nowait(indata[:, 0].copy())
        except queue.Full:
            pass

    def _on_speaking(self, speaking: bool) -> None:
        with self._lock:
            if speaking:
                if self.state not in ("off", "muted") and not self._recording:
                    self._set_state("speaking")
            elif self.state == "speaking":
                self._rest(self._after_answer())

    def _after_answer(self) -> str:
        return "followup" if self._followup_on() else "idle"

    def _followup_on(self) -> bool:
        return float(db.get_setting("voice.follow_up_seconds") or 0) > 0

    def _set_state(self, s: str, force: bool = False) -> None:
        with self._lock:
            if s != self.state or force:
                if s == "followup" and self.state != "followup":
                    self._followup_fresh = True
                if s != "followup":
                    self._command_window = 0.0  # a window that was never used must not shorten the next one
                self.state = s
                bus.emit_threadsafe("voice.state", {"state": s, "error": self.error})

    def _working(self) -> bool:
        """Whether a voice request is being read or answered (one that is being stopped doesn't count)."""
        return any(not t.cancelling() for t in self._live) or self._gen in self._waiting

    def _rest(self, default: str = "idle", force: bool = False) -> None:
        """Nothing new is being heard: show what is really going on. An answer held back while something
        else was said is spoken now, if that turned out to be nothing."""
        with self._lock:
            if self._closed:
                return
            reply = None
            if self.muted:
                state = "muted"
            elif self._recording:
                state = "listening"
            elif self._working():
                state = "thinking"
            elif self._held is not None:
                reply, self._held = self._held, None
                state = "thinking"
            elif getattr(self.speaker, "speaking", False):
                state = "speaking"
            else:
                state = default
            self._set_state(state, force)
        if reply is not None and not self._speak(reply):
            self._rest(self._after_answer())

    def _speak(self, reply: str) -> bool:
        if not (reply and db.get_setting("voice.speak_replies")):
            return False
        self.speaker.say(reply)
        return True

    # ---------- push to talk ----------

    def push_to_talk(self, down: bool, mode: str = "command") -> None:
        """Hold to talk. mode "dictate" types the words into the focused app instead."""
        if down and self._busy:
            return  # still handling the last request
        if down:
            self.ptt_mode = mode
        self.ptt = down
        if down:
            self.speaker.stop()

    def listen_toggle(self) -> None:
        """The listen shortcut: press once to start listening, as after "Hey Atlas"; press
        again while listening to send what was heard now. Called from the event loop, so it
        only leaves a note; the voice thread acts on it with the next audio block."""
        if self.muted or self.state == "off":
            return  # no audio is flowing, so the note would fire later, by surprise
        if self._busy:
            return  # still handling the last request
        self._listen_req = time.monotonic()

    # ---------- a voiceprint phrase (Settings > Voice) ----------

    def capture(self, seconds: float) -> np.ndarray:
        """Record the next few seconds of Atlas's own microphone stream, as it is (not a second microphone).
        Meanwhile nothing else hears it: the phrases say "Atlas", and must not wake it. Blocks; call it off the
        event loop. Raises RuntimeError with a message for the user when it can't."""
        with self._lock:
            if self.muted or self.state == "off" or not self.running:
                raise RuntimeError("Atlas's microphone is off. Turn it on first.")
            if self._capture is not None:
                raise RuntimeError("Already recording a phrase.")
            if self._recording or self._busy or self.state in ("listening", "thinking", "speaking"):
                raise RuntimeError("Atlas is busy. Try again in a moment.")
            cap = self._capture = _Capture(int(seconds * RATE))
        try:
            if not cap.done.wait(seconds + 3):
                raise RuntimeError("No sound came from the microphone. Check it and try again.")
            return cap.audio()
        finally:
            with self._lock:
                if self._capture is cap:
                    self._capture = None

    # ---------- stop ----------

    def stop_everything(self) -> bool:
        """The Stop button: drop what is being heard, the answer being worked out and the one being
        spoken. Called from the event loop. Returns whether there was anything to stop. The caller
        ends the requests themselves (self.requests), which the router also knows."""
        with self._lock:
            active = bool(self._recording or self._busy or self._live or self._waiting or self._held is not None
                          or self.state in ("listening", "thinking", "speaking", "followup"))
            self._gen += 1
            self._busy = self._working()
            self._drop_rec = True
            self._recording = False
            self._held = None
            self._listen_req = 0.0
            self.ptt = False
            self.speaker.stop()
            if self.state not in ("off", "muted"):
                self._set_state("idle")
        return active

    @property
    def requests(self) -> list[asyncio.Task]:
        """Every voice request being read or answered."""
        return list(self._live)

    @property
    def request(self) -> asyncio.Task | None:
        """The newest of them."""
        return self._live[-1] if self._live else None

    _task = request

    def _may_interrupt(self) -> bool:
        """Whether "Hey Atlas" counts while an answer is worked out or spoken. Not while Atlas itself
        is saying its name: the microphone hears the speakers."""
        said = getattr(self.speaker, "text", "") or ""
        return not (self.state == "speaking" and "bud" in said.lower())

    # ---------- talking over Atlas (bargein.py) ----------

    def _barge_allowed(self, now: float) -> bool:
        """The setting, read again at most once a second of audio."""
        read_at, on = self._barge_on
        if now - read_at >= BARGE_SETTING_S or now < read_at:
            try:
                on = db.get_setting("voice.barge_in") is not False
            except Exception:
                on = True
            self._barge_on = (now, on)
        return on

    def _talked_over(self, block: np.ndarray, loud: np.ndarray, now: float, before=()) -> bool:
        """Called on the voice thread for every block while Atlas is busy or speaking. before: the blocks heard
        just before (the pre-roll), for how loud the room is without Atlas's voice."""
        playing = (self.state == "speaking" and not self.muted and not self._recording
                   and bool(getattr(self.speaker, "playing", False)))
        if not playing or not self._barge_allowed(now):
            self._barge_armed = False
            return False
        if self.barge is None:
            try:
                self.barge = bargein.BargeIn(bargein.silero())
            except Exception:
                log.exception("talking over Atlas is off: its voice detector didn't load")
                self._barge_on = (now + 1e9, False)  # don't try again on every block
                return False
        if not self._barge_armed:
            self._barge_armed = True
            # A new answer: measure how loud Atlas's own voice is again, from when it is heard above the room.
            levels = [float(np.sqrt(np.mean(b * b))) for b in list(before)[:-1] if len(b)]
            self.barge.reset(room=float(np.percentile(levels, 20)) if len(levels) >= 4 else None)
        echo = getattr(self.speaker, "echo_level", None)
        try:
            ref = echo() if callable(echo) else None
        except Exception:
            ref = None
        return self.barge.accept(block, loud, ref)

    def _resume(self, left: str) -> bool:
        """What interrupted the answer was Atlas's own voice or nothing: say the rest of it."""
        with self._lock:
            if not left or self._closed or self.muted or self._recording or self._working() \
                    or self._held is not None or getattr(self.speaker, "speaking", False):
                return False
            log.info("going on with the answer")
            return self._speak(left)

    # ---------- worker ----------

    def _worker(self) -> None:
        # One bad audio block must not silently kill listening: log and carry on.
        while self.running:
            try:
                self._listen_loop()
                return
            except Exception:
                log.exception("voice loop crashed; restarting it")
                with self._lock:
                    self._recording = False
                    self._busy = self._working()
                    self._rest()

    def _listen_loop(self) -> None:
        preroll = collections.deque(maxlen=int(PREROLL_S * RATE / BLOCK))
        recording: list[np.ndarray] | None = None
        rec_started = 0.0
        last_speech = 0.0
        heard_speech = False
        chime_until = 0.0  # while the listen chime may still be in the microphone (audio time)
        followup_until = 0.0
        ptt_active = False
        watch_wake = False
        listen_active = False  # the current recording was started by the listen shortcut
        ptt_started = 0.0
        ptt_spoke = -1e9  # audio time of the last speech while push to talk is held
        stuck_for = 0.0

        def begin(with_preroll: bool, speech_already: bool, check: bool = True) -> None:
            """speech_already=False after a wake word: the pre-roll holds "Hey Atlas", but the
            command hasn't started yet, so a pause here must not end the recording.
            check: "only my voice" checks it (False for push to talk and the listen shortcut)."""
            nonlocal recording, rec_started, last_speech, heard_speech, watch_wake, chime_until
            with self._lock:
                if self.muted:
                    self._barge, self._cut = None, ""
                    return  # muted this very moment
                self._recording = True
                self._rec_gen = self._gen
                self._early = None
                self._rec_barge, self._barge = self._barge, None  # set only when talking over Atlas began it
                self._rec_cut, self._cut = self._cut, ""
                self._set_state("listening")
            recording = list(preroll) if with_preroll else []
            rec_started = audio_now
            last_speech = audio_now
            heard_speech = speech_already
            self._rec_check = check
            self._words.start()
            # Follow-up speech starts recording at once; if it turns out to be "Hey Atlas",
            # the pause after it must not end the recording, so keep the spotter listening.
            watch_wake = speech_already
            self.vad.reset()
            if not speech_already:
                # Wake word or push to talk: a soft "bip" says "go ahead". Not for follow-up
                # speech, which is already under way and would hear the sound over itself.
                earcon.play("listen")
                chime_until = audio_now + WAKE_GRACE_S

        # Time is counted in audio, not on the wall clock: if blocks arrive late (a busy
        # laptop), a pause is still measured as the pause that was actually spoken.
        audio_now = 0.0
        last_wake_refresh = 0.0
        while self.running:
            block = self.q.get()
            if block is None:
                break
            audio_now += len(block) / RATE
            loud = self.level_up(block)
            now = audio_now

            with self._lock:
                dropped, self._drop_rec = self._drop_rec or self.muted, False
                if dropped and recording is not None:
                    log.info("listening stopped by the user")
                    self.wake.reset()
                    recording = None
                self._recording = recording is not None
                if self.state != "followup":
                    followup_until = 0.0
                elif self._followup_fresh:
                    # A new window has its own time, and a voice detector without the last one's memory.
                    self._followup_fresh = False
                    followup_until = 0.0
                    self.vad.reset()
            if dropped:
                listen_active = ptt_active = watch_wake = False
                self._early = None
                self._words.stop()
                preroll.clear()
                followup_until = 0.0
                continue

            # A voiceprint phrase is being recorded: it goes there and nowhere else (it says "Atlas").
            cap = self._capture
            if cap is not None and recording is None and not self.ptt:
                if cap.take(block):
                    with self._lock:
                        if self._capture is cap:
                            self._capture = None
                    self.wake.reset()
                    preroll.clear()
                continue

            # Push-to-talk overrides everything else.
            if self.ptt and not ptt_active:
                listen_active = False
                begin(with_preroll=False, speech_already=False, check=False)
                ptt_spoke = -1e9
                ptt_active = self._recording and recording is not None
                ptt_started = now
                if not ptt_active:
                    continue
            if ptt_active:
                recording.append(block)
                # Live words only while the voice goes on, as after the wake word: a live read still running
                # when the key comes up keeps the final read waiting for the GPU.
                self.vad.accept_waveform(loud)
                if self.vad.is_speech_detected():
                    ptt_spoke = now
                if hasattr(self.vad, "empty"):
                    while not self.vad.empty():  # a key held for minutes: its segments aren't needed
                        self.vad.pop()
                if now - ptt_spoke < LIVE_PAUSE_S:
                    self._words.offer(recording, now)
                if self.ptt and now - ptt_started > PTT_MAX_S:
                    log.info("push to talk was held for %d s; its key-up got lost", PTT_MAX_S)
                    self.ptt = False
                if not self.ptt:
                    ptt_active = False
                    self._last_wake = None
                    audio, recording = np.concatenate(recording), None
                    self._submit(audio, source="dictate" if self.ptt_mode == "dictate" else "ptt")
                continue

            # The listen shortcut: a note left by listen_toggle on another thread.
            if self._listen_req:
                asked, self._listen_req = self._listen_req, 0.0
                if time.monotonic() - asked > LISTEN_REQUEST_TTL_S or self._busy:
                    pass  # too old to be what the user meant, or a request is still running
                elif recording is None:
                    # Like a wake word with no wake phrase: no pre-roll (it would hold whatever
                    # was said before the press) and no "Atlas" check on the transcript.
                    self.speaker.stop()
                    followup_until = 0.0
                    self._last_wake = None
                    begin(with_preroll=False, speech_already=False, check=False)
                    listen_active = True
                    continue
                else:
                    # Pressed again while listening: send what was heard now, without waiting
                    # for the pause. A wake-word recording keeps its "Atlas" check.
                    recording.append(block)
                    listen_active = watch_wake = False
                    self.wake.reset()
                    if heard_speech:
                        log.info("listening ended by the shortcut")
                        audio, recording = np.concatenate(recording), None
                        self._submit(audio, source="voice")
                    else:
                        log.info("listening stopped by the shortcut before any speech")
                        recording = None
                        self._nothing_heard()
                    continue

            if recording is None:
                preroll.append(block)
                # A state with nothing behind it (an answer that had no words to speak, a speaker that
                # failed) is put right: it would stay on the notch, and speaking waits for nobody.
                if self.state in ("thinking", "listening") and not self._busy \
                        or self.state == "speaking" and getattr(self.speaker, "speaking", None) is False:
                    stuck_for += len(block) / RATE
                    if stuck_for > STUCK_S:
                        stuck_for = 0.0
                        self._rest("idle" if self.state == "listening" else self._after_answer())
                else:
                    stuck_for = 0.0
                if self._busy or self.state == "speaking":
                    # "Hey Atlas" also works while Atlas thinks or talks. It used to be deaf then,
                    # for as long as a slow answer took.
                    hit = self.wake.accept(loud)
                    if hit and self._may_interrupt():
                        log.info("wake word (while %s): %s", self.state, hit)
                        self._last_wake = hit
                        left = self.speaker.stop()
                        self._cut = left if isinstance(left, str) else ""
                        bus.emit_threadsafe("voice.wake", {"phrase": hit})
                        begin(with_preroll=True, speech_already=False)
                    elif self._talked_over(block, loud, now, preroll):
                        # The user talks over the answer: stop it and listen, as after "Hey Atlas".
                        said = getattr(self.speaker, "text", "") or ""
                        left = self.speaker.stop() or ""
                        log.info("interrupted by talking (%d characters were left to say)", len(left))
                        self._last_wake = None
                        keep = list(preroll)[-int(BARGE_PREROLL_S * RATE / BLOCK):]
                        preroll.clear()
                        preroll.extend(keep)
                        self._barge = (said, left if isinstance(left, str) else "")
                        self._cut = self._barge[1]
                        begin(with_preroll=True, speech_already=True)
                    continue
                if self.state == "followup":
                    if followup_until == 0.0:
                        window = self._command_window or float(db.get_setting("voice.follow_up_seconds") or 0)
                        self._command_window = 0.0
                        followup_until = now + window
                    if now > followup_until:
                        followup_until = 0.0
                        self._set_state("idle")
                        continue
                    # The spotter hears the follow-up window too, so "Hey Atlas" + pause still works.
                    hit = self.wake.accept(loud)
                    self.vad.accept_waveform(loud)
                    if hit:
                        followup_until = 0.0
                        log.info("wake word (in follow-up): %s", hit)
                        self._last_wake = hit
                        bus.emit_threadsafe("voice.wake", {"phrase": hit})
                        begin(with_preroll=True, speech_already=False)
                    elif self.vad.is_speech_detected():
                        followup_until = 0.0
                        self._last_wake = None
                        begin(with_preroll=True, speech_already=True)
                    continue
                # Keep the spotter fresh: rebuild it when its settings change, and start a new
                # stream every few minutes in a quiet moment (and after the laptop wakes up).
                # A stream left running for hours stopped hearing the wake word once.
                if self._wake_rebuild:
                    self._wake_rebuild = False
                    self._wake_refresh = False
                    try:
                        from .wake import WakeWord

                        self.wake = WakeWord()
                    except Exception:
                        log.exception("couldn't rebuild the wake word; keeping the old one")
                    last_wake_refresh = now
                elif self._wake_refresh or now - last_wake_refresh > WAKE_REFRESH_S:
                    if self._wake_refresh or max(float(np.abs(b).max()) for b in list(preroll)[-16:]) < 0.02:
                        self._wake_refresh = False
                        self.wake.reset()
                        last_wake_refresh = now
                hit = self.wake.accept(loud)
                if hit:
                    log.info("wake word: %s", hit)
                    self._last_wake = hit
                    self.speaker.stop()
                    bus.emit_threadsafe("voice.wake", {"phrase": hit})
                    begin(with_preroll=True, speech_already=False)
                continue

            # Recording a command: stop at the end of speech.
            recording.append(block)
            if watch_wake:
                hit = self.wake.accept(loud)
                if hit:
                    log.info("wake word (in follow-up): %s", hit)
                    self._last_wake = hit
                    bus.emit_threadsafe("voice.wake", {"phrase": hit})
                    watch_wake = False
                    rec_started = last_speech = now  # wait for the command, as after any wake word
                    heard_speech = False
                elif now - rec_started > WAKE_IN_FOLLOWUP_S:
                    watch_wake = False
            self.vad.accept_waveform(loud)
            if chime_until and now >= chime_until:
                chime_until = 0.0
                if not heard_speech:
                    self.vad.reset()  # forget the chime: only speech from here on starts the command
            # The first moments after a wake word hold the notch's chime; don't take it for speech.
            if self.vad.is_speech_detected() and (heard_speech or now - rec_started > WAKE_GRACE_S):
                last_speech = now
                heard_speech = True
                self._early = None  # they went on talking: what was read so far is not the whole command
            pause = now - last_speech
            if heard_speech and pause < LIVE_PAUSE_S:
                self._words.offer(recording, now)
            if heard_speech and self._early is None and pause > EARLY_STT_S and now - rec_started > 0.8:
                self._words.drop_pending()  # the early read has all of it: a live read queued now only delays it
                self._early = self._start_early(recording)
            too_long = now - rec_started > MAX_UTTERANCE_S
            enough = END_SILENCE_DONE_S if self._early is not None and self._early.complete else END_SILENCE_S
            ended = heard_speech and pause > enough and now - rec_started > 1.0
            nothing = not heard_speech and now - rec_started > NO_SPEECH_TIMEOUT_S
            if nothing:
                log.info("no command after %s (no speech for %d s)",
                         "the listen shortcut" if listen_active else "the wake word", NO_SPEECH_TIMEOUT_S)
                recording = None
                listen_active = False
                self.wake.reset()
                self._nothing_heard()
            elif ended or too_long:
                listen_active = False
                audio, recording = np.concatenate(recording), None
                self.wake.reset()
                self._submit(audio, source="voice")

    def _nothing_heard(self) -> None:
        self._words.stop()
        with self._lock:
            self._recording = False
            self._early = None
            self._rest()

    def _start_early(self, recording: list[np.ndarray]) -> "_EarlyText | None":
        """Transcribe what was said so far while waiting to see whether the pause is the end."""
        early = _EarlyText()
        coro = early.read(np.concatenate(recording))
        try:
            if not self.loop.is_running():
                raise RuntimeError("no event loop")
            early.future = asyncio.run_coroutine_threadsafe(coro, self.loop)
        except Exception:
            coro.close()
            log.debug("early transcription not started", exc_info=True)
        return early

    def _submit(self, audio: np.ndarray, source: str) -> None:
        early, self._early = self._early, None
        wake = self._last_wake if source == "voice" else None
        self._words.stop()  # the final words replace the live ones; a live read still running is not shown
        check_voice, self._rec_check = self._rec_check and source == "voice", False
        with self._lock:
            gen = self._rec_gen
            barge, self._rec_barge = (self._rec_barge if source == "voice" else None), None
            cut, self._rec_cut = (self._rec_cut if source == "voice" else ""), ""
            # A bare "Hey Atlas" too short to judge: the command after it is judged together with it.
            carry, self._voice_carry = self._voice_carry, None
            prior = carry if check_voice and wake is None else None
            self._recording = False
            self._waiting.append(gen)
            self._busy = self._working()
            self._rest()
        coro = self._process(audio, source, wake, early, gen, barge, check_voice, prior, cut)
        try:
            asyncio.run_coroutine_threadsafe(coro, self.loop)
        except Exception:
            # The event loop is gone (shutting down): nothing may wait for it.
            coro.close()
            with self._lock:
                self._waiting.remove(gen)
                self._busy = self._working()
                self._rest()
            raise

    async def _process(self, audio: np.ndarray, source: str, wake: str | None = None,
                       early: "_EarlyText | None" = None, gen: int | None = None,
                       barge: tuple[str, str] | None = None, check_voice: bool = False,
                       prior: np.ndarray | None = None, cut: str = "") -> None:
        """barge: (what Atlas was saying, what was left of it) when talking over Atlas started this recording.
        check_voice: "only my voice" judges it; prior: a bare "Hey Atlas" before it, too short to judge alone (the
        two are judged together, and too little speech then is not acted on). cut: what the wake word or the
        talking left of an answer, said after all when it wasn't the owner."""
        me = asyncio.current_task()
        resume: str | None = None  # the rest of the interrupted answer, to say if this was nothing
        with self._lock:
            if gen is not None:
                self._waiting.remove(gen)
            stopped = gen is not None and gen != self._gen
            if not stopped:
                self._live.append(me)
            self._busy = self._working()
        if stopped:
            log.info("stopped before it was read")
            self._settle("idle")
            return
        after: str | None = "idle"  # the state to show if nothing else is going on; None: the speaker shows it
        window = 0.0  # how long to wait for a command, when it isn't the usual follow-up time

        def others() -> tuple[list[asyncio.Task], bool]:
            """The earlier requests still going on, and whether a newer one has begun."""
            i = self._live.index(me)
            return ([t for t in self._live[:i] if not t.cancelling()],
                    any(not t.cancelling() for t in self._live[i + 1:]) or self._gen in self._waiting)

        try:
            t0 = time.monotonic()
            # "Only my voice": whose voice it is is worked out (on the CPU) while the words are read.
            voice_check = None
            if check_voice and speaker.gate_on():
                voice_check = asyncio.ensure_future(
                    asyncio.to_thread(speaker.verify, np.concatenate([prior, audio]), strict=True) if prior is not None
                    else asyncio.to_thread(speaker.verify, audio))
            unjudged = False  # the voice check let it through without telling whose voice it was
            text, read = "", False
            if early is not None and early.future is not None:
                try:
                    text, engine = await asyncio.wrap_future(early.future)
                    # The early read had all the speech (talking again drops it), the rest is the pause: "nothing said"
                    # stands, rather than the same words read and thrown away a second time.
                    read = True
                except Exception as e:
                    log.info("early transcription failed (%s); reading it again", e.__class__.__name__)
            if not read:
                text, engine = await transcribe(audio)
            log.info("heard (%s, %.1f s, %s, %.2f s to read): %r", source, len(audio) / RATE, engine,
                     time.monotonic() - t0, text)
            await bus.emit("voice.transcript", {"text": text, "engine": engine})
            if barge is not None:
                # The recording starts half a second before the user spoke, so it may open with Atlas's own last
                # words: "in the evening. Stop." is a stop, and never a reason to go on with the answer.
                rest = bargein.after_echo(text, barge[0]) if text else ""
                if rest and rest != text.strip() and _is_stop_said(rest):
                    log.info("a stop said over the answer, after its own words: %r", text[:80])
                    text = rest
                elif not text or len(text) < 2 or (bargein.is_echo(text, barge[0]) and not _is_stop_said(text)):
                    # Laptop speakers are loud in the microphone: what stopped the answer was its own sound.
                    if text:
                        log.info("ignored Atlas's own voice: %r", text[:80])
                    resume = barge[1]
                    return
            if not text or len(text) < 2:
                return  # what interrupted the request in progress was nothing: it goes on
            if source == "dictate":
                # The user is holding the key in another app: type what they said there.
                from ..tools.input import type_unicode, wait_for_modifiers_released

                await asyncio.to_thread(wait_for_modifiers_released)
                await asyncio.to_thread(type_unicode, text if text.endswith((" ", "\n")) else text + " ")
                return
            # Second-stage check: the recording includes the wake phrase (pre-roll), so the
            # transcript should mention Atlas near the start. If it doesn't, the spotter
            # fired on something else (TV, conversation): ignore it.
            if wake and db.get_setting("voice.verify_wake") is not False and not confirms_wake(text):
                log.info("ignored wake word not confirmed by the transcript: %s", text[:80])
                return
            if wake:
                text = name_misheard(text)  # "At last, open YouTube" -> "Atlas, open YouTube"
            if voice_check is not None:
                mine, score = await voice_check
                if not mine:
                    log.info("ignored: not the owner's voice (score %s): %s",
                             "-" if score is None else f"{score:.2f}", text[:80])
                    resume = cut or None  # the answer it stopped goes on
                    return
                unjudged = score is None
            from ..router.router import router
            from ..router.rules import clean

            command = clean(text)
            # Said clearly, so it takes over from what is still being worked on or waits to be spoken.
            earlier, _ = others()
            with self._lock:
                held, self._held = self._held, None
            if is_stop(command):
                # Every request, also one typed in the notch or sent from the phone.
                if router.stop_all(earlier) or held is not None:
                    log.info("stopped by voice")
                    return
            elif earlier:
                log.info("a new request replaces the one in progress")
                for t in earlier:
                    router.stop(t)
            if not command:
                # Just "Hey Atlas": keep listening for the command instead of sending nothing anywhere.
                with self._lock:
                    if not self._recording and not others()[1]:
                        log.info("wake phrase only; waiting %d s for the command", COMMAND_WINDOW_S)
                        after, window = "followup", COMMAND_WINDOW_S
                        if unjudged and speaker.gate_on():
                            self._voice_carry = audio if prior is None else np.concatenate([prior, audio])
                return
            t1 = time.monotonic()
            reply = await self.handle_text(text, source)
            log.info("answered in %.1f s", time.monotonic() - t1)
            if me.cancelling():
                return  # stopped as it ended: what it would have said is not wanted
            with self._lock:
                if self._recording or others()[1]:
                    # They may be saying the next thing: the answer is shown, not talked over them. It is
                    # spoken once that turns out to be nothing.
                    self._held = reply or None
                    return
                after = None if self._speak(reply) else self._after_answer()
        except asyncio.CancelledError:
            log.info("voice request stopped")
        except Exception:
            log.exception("voice request failed")
        finally:
            with self._lock:
                self._live.remove(me)
                self._busy = self._working()
                if resume and self._resume(resume):
                    after = None  # the speaker shows "speaking", and what comes after it
                if after is not None:
                    self._settle(after, window)

    def _settle(self, after: str, window: float = 0.0) -> None:
        """A request ended. One that was stopped, or came to nothing, may end well after the one that replaced
        it, so it never closes the follow-up window that one opened."""
        with self._lock:
            if after == "idle" and self.state == "followup":
                after, window = "followup", self._command_window
            self._command_window = window
            self._rest(after)
            if self.state != "followup":
                self._command_window = 0.0

    async def process_samples(self, audio: np.ndarray, source: str = "upload") -> str:
        """Transcribe and handle audio that didn't come from the mic (phone, tests)."""
        text, _ = await transcribe(audio)
        await bus.emit("voice.transcript", {"text": text, "engine": "upload"})
        if not text:
            return ""
        return await self.handle_text(text, source)


class _EarlyText:
    """A transcript started in the pause after the user's words, before the pause is known to be the end."""

    def __init__(self) -> None:
        self.future = None
        self.complete = False  # the words are a whole command Atlas knows: no need to wait out the pause

    async def read(self, audio: np.ndarray) -> tuple[str, str]:
        text, engine = await transcribe(audio)
        try:
            self.complete = await asyncio.to_thread(is_whole_command, text)
        except Exception:
            log.debug("early check failed", exc_info=True)
        return text, engine


class _LiveWords:
    """What has been said so far, read about every 0.6 s while a command is recorded and sent as voice.partial
    for the notch and the phone. One read at a time, on its own thread; a read that finishes after the recording
    ended (or was dropped) is not shown. The final transcript (voice.transcript) replaces these words."""

    def __init__(self) -> None:
        self._cond = threading.Condition()
        self._rec = 0          # which recording; raised by start and stop
        self._want: tuple[int, list[np.ndarray]] | None = None
        self._last = -1e9      # audio time of the last read asked for
        self._shown = ""
        self._thread: threading.Thread | None = None
        self.reads = 0         # how many live reads were made (for the log and tests)
        self.warm = False      # load the speech model for them if needed (set when the real mic starts)

    def start(self) -> None:
        with self._cond:
            self._rec += 1
            self._want, self._last, self._shown = None, -1e9, ""

    def stop(self) -> None:
        with self._cond:
            self._rec += 1
            self._want = None

    def drop_pending(self) -> None:
        """A read asked for but not begun is not wanted any more (the early or final read comes first)."""
        with self._cond:
            self._want = None

    def offer(self, recording: list[np.ndarray], now: float) -> None:
        """Called by the voice thread with the recording so far; asks for a read when one is due."""
        if now - self._last < LIVE_EVERY_S:
            return
        self._last = now
        with self._cond:
            self._want = (self._rec, list(recording))
            if self._thread is None:
                self._thread = threading.Thread(target=self._run, daemon=True, name="live-words")
                self._thread.start()
            self._cond.notify()

    def _run(self) -> None:
        while True:
            with self._cond:
                while self._want is None:
                    self._cond.wait()
                rec, blocks = self._want
                self._want = None
            try:
                text = read_partial(np.concatenate(blocks), self.warm) if blocks else ""
                self.reads += 1
            except Exception:
                log.debug("live words failed", exc_info=True)
                continue
            with self._cond:
                if rec != self._rec or not text or text == self._shown:
                    continue
                self._shown = text
                # Sent under the lock: once stop() has returned, no older words can follow the final ones.
                bus.emit_threadsafe("voice.partial", {"text": text})


class _Capture:
    """A voiceprint phrase being recorded from the voice thread's audio."""

    def __init__(self, n: int) -> None:
        self.n = max(n, BLOCK)
        self.blocks: list[np.ndarray] = []
        self.got = 0
        self.done = threading.Event()

    def take(self, block: np.ndarray) -> bool:
        """Keep a block; True once there is enough."""
        if not self.done.is_set():
            self.blocks.append(block.copy())
            self.got += len(block)
            if self.got >= self.n:
                self.done.set()
        return self.done.is_set()

    def audio(self) -> np.ndarray:
        return np.concatenate(self.blocks)[: self.n] if self.blocks else np.zeros(0, np.float32)


# "open Spotify and ..." isn't finished, whatever the pause.
UNFINISHED = re.compile(r"(?:\b(?:and|then|aur|phir|or|to|the|a|an|in|on|for|by|with|my|of|please|open|play|search|"
                        r"called|named|write|type|note|remind|remember|that|mein|pe|par|ko|ka|ki)|,|\.\.\.|…|-)\W*$", re.I)


# Commands that are over when they are over. Not those with words of the user's own (a note, a search, a
# song: "note that call mom ... tomorrow"), nor opening something, which people go on from ("and play ...").
CLOSED_COMMANDS = {"media_control", "set_volume", "change_volume", "get_volume", "mute", "set_brightness",
                   "change_brightness", "current_time", "take_screenshot", "lock_screen", "minimize_window",
                   "maximize_window", "snap_window", "close_app", "close_tabs"}


def is_whole_command(text: str) -> bool:
    """A finished command the local rules know. False when unsure: waiting costs a third of a second."""
    from ..router import rules

    if not rules.clean(text) or UNFINISHED.search(text.strip().rstrip(".?!")):
        return False
    steps = rules.parse(text)
    return bool(steps) and all(name in CLOSED_COMMANDS for name, _ in steps)


# Ways speech-to-text writes "Atlas" in a short wake phrase: anywhere in the first three words ...
# (ATLAS_SPELLINGS and GREETINGS live in wakenames, so rules.clean() takes off every spelling this check accepts.)
# ... also as two words, "At las, open YouTube" ...
ATLAS_SPLIT = re.compile(r"\b" + ATLAS_SPLIT_PATTERN + r"\b", re.I)
# ... and in Hindi (Devanagari) or Urdu letters, opening the sentence.
ATLAS_NATIVE = re.compile("^(?:हे|हाय|अरे|ہے|ہائے)?\\s*(?:[एऐअआ]ट[्]?ल[ा]?स|ا[یي]?ٹ[ْ]?ل[ا]?س)")
# Ordinary words heard instead of "Atlas" ("at last" above all): they count only when they open the sentence and a
# command the rules know follows, as with SOUNDS_LIKE below. "At last, the train is here" stays talk.
ATLAS_SOUNDS_LIKE = (("at", "last"), ("at", "least"), ("at", "loss"), ("at", "less"), ("at", "list"), ("atlast",),
                     ("outlast",), ("at", "lust"), ("atleast",))
# The old name, Buddy, still counts while people get used to the new one (BUDDY_SPELLINGS), and words that also
# mean something else must open the sentence (BUDDY_OPENING: "badi" is Hindi for big).
BUDDY_NATIVE = re.compile("^(?:हे|हाय|अरे|ہے)?\\s*(?:ब[ा-ौ]?[डड़दऱ]+[़्]*[डड़दध]*[ि-ौ]|ب[ڈڑد]{1,2}[یہے])")
# Heard instead of "Atlas", but ordinary words: they count only when a command Atlas knows follows.
SOUNDS_LIKE = {"but", "bad", "bat", "bar", "baby", "bird", "better", "ready", "daddy", "buy", "bye", "bet", "bought",
               "bada", "bhai", "birth", "barely"}
# The two it is heard as most, with a plain order straight after: that is enough, as the rest may be misheard too
# ("But play Huss Huss from ..."). "But close the window please" is talk, unless Atlas knows the command.
BUT_AN_ORDER = re.compile(r"(?:but|bad) (?:i said )?(?:(?:play|search) \w|(?:open|close) (?!(?:the|a|an|your|my|his|her|their|"
                          r"our|it|that|this|up|to|with)\b)\w|stop(?: it| that| now| please| talking)?$)", re.I)
COMMAND_WORDS = re.compile(
    r"(?:i said |please |can you |could you |just )*(?:open|close|play|pause|stop|search|find|turn|set|mute|unmute|"
    r"increase|decrease|raise|lower|take|add|remind|remember|create|make|write|read|send|call|start|show|tell|what|"
    r"what's|who|when|where|how|minimi[sz]e|maximi[sz]e|lock|switch|next|previous|skip|cancel|delete|go to|"
    r"\w+ (?:kholo|chalao|bajao|band)|kholo|chalao|bajao|gaana|gana|awaaz|awaz)\b", re.I)
# The orders among COMMAND_WORDS: after "at last" (Atlas, misheard) they make it a command without the rules
# knowing the rest. Not the question words: "At last, what a relief" is talk.
ORDER_WORDS = re.compile(
    r"(?:please |just )*(?:open|close|play|pause|stop|search|find|turn|set|mute|unmute|increase|decrease|raise|lower|"
    r"take|add|remind|remember|create|make|write|read|send|call|start|show|tell me|minimi[sz]e|maximi[sz]e|lock|"
    r"switch|skip|cancel|delete|go to|\w+ (?:kholo|chalao|bajao|band karo)|kholo|chalao|bajao)\b", re.I)
STOP = re.compile(r"(?:please )?(?:stop(?: it| that| talking| please| now| everything)?|cancel(?: it| that)?|"
                  r"never ?mind|shut up|be quiet|quiet|ruk(?:o| ja| jao)?|bas(?: karo)?|chup(?: ho ja(?:o)?| karo)?|"
                  r"rehne do|forget it)\W*", re.I)


def is_stop(command: str) -> bool:
    from ..router import hinglish

    return bool(STOP.fullmatch(command.strip())) or hinglish.is_stop(command)


def _is_stop_said(text: str) -> bool:
    """A transcript that is a stop, as said ("Stop.") or once "Atlas" and the like are taken off."""
    from ..router.rules import clean

    try:
        cleaned = clean(text)
    except Exception:
        cleaned = text
    return is_stop(text) or bool(cleaned and is_stop(cleaned))


def confirms_wake(text: str) -> bool:
    """Whether the transcript bears out the wake word: it opens with something like "Atlas" (or the old name,
    "Atlas"), or it is plainly a command whose first word was misheard ("At last, play ...", "open YouTube")."""
    t = text.strip()
    if ATLAS_NATIVE.search(t) or BUDDY_NATIVE.search(t) or _mentions_buddy_early(text):
        return True
    words = re.findall(r"[a-z']+", text.lower())
    if words and words[0] in GREETINGS:
        words = words[1:]
    if not words:
        return False
    if words[0] in BUDDY_OPENING:
        return True
    if BUT_AN_ORDER.match(" ".join(words)):
        return True
    said = text
    heard = next((s for s in ATLAS_SOUNDS_LIKE if tuple(words[:len(s)]) == s), None)
    if heard is None and words[0] in SOUNDS_LIKE:
        heard = (words[0],)
    if heard:
        # What follows the misheard name, as it was written.
        said = re.sub(r"^.*?\b" + r"\W+".join(heard) + r"\b[\s,.!?]*", "", text, count=1, flags=re.I | re.S)
        words = words[len(heard):]
    if not words or len(words) > 12 or not COMMAND_WORDS.match(" ".join(words)):
        return False
    if heard in ATLAS_SOUNDS_LIKE:
        # "At last, remind me at 6": the name, then an order. A question ("At last, what a day") is not enough.
        if ORDER_WORDS.match(" ".join(words)):
            return True
    try:
        from ..router import rules

        return rules.parse(said) is not None
    except Exception:
        log.debug("wake check failed", exc_info=True)
        return False


_SOUNDS_LIKE_OPENING = re.compile(
    r"^(\W*(?:(?:" + "|".join(sorted(GREETINGS, key=len, reverse=True)) + r")\b\W*)?)("
    + "|".join(r"\W+".join(s) for s in ATLAS_SOUNDS_LIKE) + r"|at\W*l(?:a|u|aa)ss?)\b", re.I)


def name_misheard(text: str) -> str:
    """The name as said, where speech to text wrote ordinary words for it at the start ("At last, open YouTube",
    "Hey at las, play ..."): so the wake phrase is taken off like any other, and the rest is read as the command.
    Only for a transcript the wake word started and confirms_wake let through."""
    return _SOUNDS_LIKE_OPENING.sub(lambda m: m.group(1) + "Atlas", text, count=1)


def _mentions_buddy_early(text: str, within: int = 3) -> bool:
    """The name, Atlas (or the old one, Buddy), in the first three words."""
    words = re.findall(r"[a-z]+", text.lower())[:within]
    return any(w in ATLAS_SPELLINGS or w in BUDDY_SPELLINGS for w in words) \
        or bool(ATLAS_SPLIT.search(" ".join(words)))


names_wake_early = _mentions_buddy_early
