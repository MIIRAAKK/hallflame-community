"""Gemini Live: bounded media, independent tool execution and reconnectable sessions."""
from __future__ import annotations

import asyncio
import contextlib
import logging
import re
import threading
import time
from collections import deque

import numpy as np
from google import genai
from google.genai import types

from hallflame.agent.assistant import Assistant
from hallflame.agent import visual
from hallflame.agent.tools import LONG_TOOLS, VOICE_DECLARATIONS, system_prompt
from hallflame.config import Settings, in_beta
from hallflame.voice.echo import EchoGuard, Player
from hallflame.voice.health import NetHealth
from hallflame.voice.screenfeed import ScreenFeed
from hallflame.voice.transport import LiveStall, LiveTransport

log = logging.getLogger(__name__)
IN_RATE, OUT_RATE, CHUNK = 16_000, 24_000, 800  # 50 ms
RECONNECT_DELAYS = (0.5, 1, 2, 5, 10, 20)
MAX_MIC_AGE = 0.45
MAX_AUDIO_FRAMES = 10
OPEN_TIMEOUT = 18
STOP = re.compile(r"^(?:стоп|остановись|останови(?:сь| задачу)?|отмени(?: задачу| команду)?|"
                  r"stop|cancel)(?:[,.!]?\s+(?:отмени задачу|остановись|пожалуйста))?[.!?…]*$", re.I)


def is_bad_key(exc: Exception) -> bool:
    text = str(exc).lower()
    return ("api key not valid" in text or "api_key_invalid" in text
            or "permission_denied" in text and "key" in text)


def voice_tools(non_blocking: bool = True, *, explicit_blocking: bool = False) -> list[dict]:
    decls = []
    for d in VOICE_DECLARATIONS:
        d = dict(d)
        if non_blocking and d["name"] in LONG_TOOLS:
            d["behavior"] = "NON_BLOCKING"
        elif explicit_blocking and non_blocking:
            d["behavior"] = "BLOCKING"
        decls.append(d)
    return [{"function_declarations": decls}]


def _reason(exc: Exception) -> str:
    if isinstance(exc, LiveStall):
        return exc.stage
    if "keepalive ping timeout" in str(exc).lower():
        return "ping_timeout"
    if "no close frame" in str(exc).lower():
        return "missing_close"
    if isinstance(exc, TimeoutError):
        return "connect_timeout"
    return type(exc).__name__


class LiveVoice:
    def __init__(self, settings: Settings, assistant: Assistant, on_caption=lambda _t: None,
                 on_level=lambda _l: None, on_voice_state=lambda _s: None, on_status=lambda _s: None,
                 on_bad_key=lambda: None, on_ack=lambda _k: None, on_net=lambda _s, _d: None):
        self.settings = settings
        self.assistant = assistant
        self.player = Player(OUT_RATE)
        self.echo = EchoGuard(settings.echo_guard, speaking=lambda: self.player.playing,
                              on_barge_in=self._barge_in)
        self._muted = settings.start_muted
        self.non_blocking = True
        self.feed = ScreenFeed(assistant.agent, settings.screen_feed, continuous=True)
        assistant.on_action = lambda: self.feed.poke() if not self.muted else None
        assistant.shown = lambda: self.feed.shown
        self._on_caption = on_caption
        self._on_level = on_level
        self._on_voice_state = on_voice_state
        self._on_status = on_status
        self._on_bad_key = on_bad_key
        self._on_ack = on_ack
        self.health = NetHealth(on_net)
        self._asked_at = None
        self._voice_state = self._caption = self._heard = ""
        self._text_queue = asyncio.Queue(maxsize=8)
        self._local_text = asyncio.Queue(maxsize=6)
        self._guide_queue = asyncio.Queue(maxsize=1)
        self._guide_next_turn = -1
        self._guide_voice_only = False
        self._guide_waiting = False
        self._hint_id = 0
        self._hint_label = ""
        self._hint_audio = bytearray()
        self._hint_verified = False
        self._hint_shown = False
        self._hint_sent = False
        self._visual_turn = -1
        self._last_signal = 0.0
        self._fast_vad = True
        assistant.agent.on_guide_hint = self._publish_guide_hint
        assistant.agent.on_guide_clear = self._retire_guide_hint
        self._local_worker = None
        self._loop = None
        self._session = self._wire = None
        self._resume_handle = None
        self._clean_turn = False
        self._cancelled = set()
        self._seen = deque(maxlen=256)
        self._active = self._long = None
        self._jobs = asyncio.Queue(maxsize=16)
        self._mic = deque(maxlen=MAX_AUDIO_FRAMES)
        self._mic_lock = threading.Lock()
        self._mic_ready = asyncio.Event()
        self._dropped = self._epoch = 0
        self._memory_turn = 0
        self._memory_claimed = set()
        self._hushed = self._reply_audio = False
        self._expect_speech = False
        self._allow_actions = True
        self._last_mic_at = 0.0
        self.island = None
        self._phase = "connecting"
        self._last_level = 0.0
        self._audio_progress = None

    def publish_state(self):
        if self.island is None:
            return
        if self._session is None:
            phase = self._phase
        elif self.assistant.agent.task_running or self._active or self._long:
            phase = "executing"
        elif not self._hushed and self.player.playing:
            phase = "speaking"
        elif self._asked_at or self._expect_speech:
            phase = "thinking"
        else:
            phase = "muted" if self.muted else "listening"
        self.island.publish(phase, self.muted)

    def _mute_changed(self):
        if self.muted:
            if self._hint_label:
                self.hush()
                self._show_hint(self._hint_id)
            self.feed.suspend()
        elif self._session is not None:
            self.feed.wake()
        self.publish_state()

    def _post(self, callback, *args):
        loop = self._loop
        if loop and not loop.is_closed():
            with contextlib.suppress(RuntimeError):
                loop.call_soon_threadsafe(callback, *args)

    @property
    def muted(self) -> bool:
        return self._muted

    @muted.setter
    def muted(self, value: bool) -> None:
        if self._muted == value:
            return
        self._muted = value
        self._post(self._mute_changed)
        with self._mic_lock:
            self._mic.clear()
        if value:
            self._post(self._mic_ready.set)
            self._on_level(0.0)

    def send_text(self, text: str) -> None:
        def enqueue():
            if STOP.fullmatch(text.strip()):
                self.stop_task()
            elif self._local_worker is not None and not self._local_worker.done() and not self._local_text.full():
                self._local_text.put_nowait((self._epoch, text))
            elif self._session is None or self._text_queue.full():
                self._on_status("Error: not sent. Wait for a connection and try again.")
            else:
                self._text_queue.put_nowait(text)
        self._post(enqueue)

    async def _direct_text(self):
        from hallflame.agent.shortcuts import parse
        while True:
            epoch,text=await self._local_text.get()
            try:
                router=getattr(self.assistant,"memory_route",None)
                if epoch != self._epoch:
                    continue
                if self._request_guide_next(text):
                    self._on_status("Проверяю следующий шаг…")
                    self._on_caption("Hallflame: Проверяю следующий шаг…")
                    continue
                if visual.requested(text):
                    await self._direct_guide(text, epoch)
                    continue
                route=await asyncio.to_thread(router,text) if router and text.strip() else None
                cmd=("memory",{"route":route}) if route else await asyncio.to_thread(parse,text)
                if epoch!=self._epoch:
                    continue
                if not cmd:
                    if self._session is not None and not self._text_queue.full():
                        self._text_queue.put_nowait(text)
                    else:
                        self._on_status("Error: not sent. Wait for a connection and try again.")
                    continue
                async def reply(result):
                    if epoch!=self._epoch:return
                    self._on_caption("Hallflame: "+result[:180])
                    error=result.startswith(("error","blocked","denied","question","cancelled","warning"))
                    self._on_ack("error" if error else "done")
                    self._on_status(result[:150])
                self.assistant.user_words=text
                await self.assistant.handle(*cmd,reply)
            except Exception as exc:
                log.warning("Local command failed (%s)",type(exc).__name__)
                self._on_status("Error: local command failed. No retry.")

    async def _direct_guide(self, text, epoch):
        if epoch != self._epoch:
            return
        self._guide_waiting = True
        self._allow_actions = False
        self.hush()
        self.assistant.user_words = text

        async def reply(result):
            if epoch == self._epoch and not self._active_guide():
                self._guide_waiting = self._guide_voice_only = False
                self._expect_speech = False
                self._on_status(result[:150])
                self._on_caption("Hallflame: " + result.split(": ", 1)[-1][:180])
                self.publish_state()

        await self.assistant.handle("do_task", {"mode": "guide", "task": text}, reply)

    def _active_guide(self) -> bool:
        agent=self.assistant.agent
        return bool(getattr(agent,"mode","")=="guide" and agent.task_running and not agent.cancel.is_set())

    def _request_guide_next(self, words: str) -> bool:
        if not re.fullmatch(r"(?i)\s*(?:(?:ну|давай)[, ]+)?(?:далее|дальше|что дальше|следующий(?: шаг)?|следующ(?:ая|ую) подсказк[ау]|нов(?:ая|ую)(?: подсказк[ау])?|продолжай|готово|(?:я )?сделал[аи]?|сделано|next(?: step)?|continue|done)(?:[, ]+пожалуйста)?[\s.!?,]*",words):
            return False
        advance=getattr(self.assistant.agent,"advance_guide",None)
        if not advance or not advance():
            return False
        planner = getattr(self.assistant, "planner", None)
        if planner and getattr(planner.backend, "plan", False):
            planner.stop_inference()
        self._guide_waiting=True
        self._guide_next_turn=self._memory_turn
        self._allow_actions=False
        self.hush()
        return True

    def _publish_guide_hint(self, label: str):
        if not self._active_guide():return
        # Keep only the latest authoritative marker; never queue old instructions.
        while not self._guide_queue.empty():
            self._guide_queue.get_nowait()
        self._guide_queue.put_nowait((self._epoch,self._memory_turn,label))
        self._guide_waiting=True
        self._allow_actions=False
        self._hint_id = getattr(self, "_hint_id", 0) + 1
        self._hint_sent = self._hint_verified = self._hint_shown = False
        self._hint_label = label
        self._hint_audio = bytearray()
        self._hint_at = time.monotonic()
        self._caption = ""
        if self.muted or getattr(self, "_wire", None) is None:
            self._on_caption("Подсказка: " + label)
            self._hint_shown = True
            return False
        # A visual must survive a delayed, missing or rejected spoken response.
        asyncio.get_running_loop().call_later(.85, self._show_hint, self._hint_id)
        return True

    def _retire_guide_hint(self):
        self._hint_id += 1
        if self._hint_label:
            self.hush()
            self._on_caption("")
        self._hint_label = ""
        self._hint_audio.clear()
        self._hint_sent = self._hint_verified = False
        self._guide_waiting = self._active_guide()
        self._guide_voice_only = False
        while not self._guide_queue.empty():
            self._guide_queue.get_nowait()

    def _show_hint(self, revision, dac=None):
        if revision != self._hint_id or not self._active_guide() or not self._hint_label:
            return
        now = time.monotonic()
        if dac is not None and not self._hint_shown and dac - now > .028:
            asyncio.get_running_loop().call_later(dac - now - .025, self._show_hint, revision, dac)
            return
        if not self._hint_shown:
            self._hint_shown = True
            self.assistant.agent.present_hint()
            self._on_caption("Подсказка: " + self._hint_label)
            log.info("Guide visual ready_ms=%d", (now - self._hint_at)*1000)
        if dac is not None:
            log.info("Guide Puck playback_ms=%d", (dac - self._hint_at)*1000)

    def _guide_audio(self, data):
        if not self._hint_label or self._hushed or self.muted or not self._active_guide():
            return
        expected = re.findall(r"\w+", self._hint_label.casefold())
        spoken = re.findall(r"\w+", self._caption.casefold())
        if self._hint_verified and spoken:
            # A matching prefix does not license a second sentence. Stop
            # immediately on an extra word or a different target.
            if len(spoken) > len(expected) or not " ".join(expected).startswith(" ".join(spoken)):
                self.hush()
                log.info("Guide stopped an unrelated spoken continuation")
                return
        if not self._hint_verified:
            # Old Live responses can cross an interruption. Only speak text
            # that matches this marker, never the model's independent tutorial.
            if data and len(self._hint_audio) < OUT_RATE * 2 * 6:
                self._hint_audio.extend(data)
            # Live sends long labels in separate transcript fragments. Align
            # the pointer with the first verified phrase, not the last one.
            size = min(2, len(expected))
            if (not size or spoken[:size] != expected[:size]
                    or not " ".join(expected).startswith(" ".join(spoken))):
                return
            self._hint_verified = True
            data = bytes(self._hint_audio)
            self._hint_audio.clear()
        if data:
            first = not self._hint_sent
            revision = self._hint_id
            def started(dac):
                self._post(self._show_hint, revision, dac)
            self.player.write(data, on_play=started if first else None)
            self._hint_sent = True
            self._wire.counts["played"] += 1
            self.publish_state()

    async def _guide_speaker(self, wire):
        while True:
            epoch,turn,label=await self._guide_queue.get()
            if epoch!=self._epoch or turn!=self._memory_turn or not self._active_guide() or self.muted:
                continue
            # This is generated guide content, not a fresh user instruction.
            # Block any tool call emitted in response until the user actually speaks.
            self._guide_voice_only=True
            revision = self._hint_id
            self._allow_actions=False
            self._guide_waiting=False
            self.player.flush()
            self._hushed=False
            self.echo.new_reply()
            self._expect_speech=True
            await wire.send("guide_hint",lambda:wire.session.send_realtime_input(
                text="(HALLFLAME_GUIDE_HINT: Произнеси эту подсказку на русском дословно. Названия меню оставь как написано. Никаких дополнительных слов и вызовов инструментов.)\n"+label),
                valid=lambda:epoch==self._epoch and turn==self._memory_turn and revision==self._hint_id
                and self._active_guide() and not self.muted)

    def hush(self) -> None:
        """Keep late chunks of this answer muted until the turn boundary."""
        self._hushed = True
        self.echo.barged_in = True
        self.player.flush()

    def _barge_in(self) -> None:
        self.hush()

    def stop_task(self) -> None:
        """Thread-safe emergency stop, including calls still waiting in the queue."""
        self.assistant.agent.cancel.set()
        self.hush()
        self._post(self._stop)

    def _stop(self) -> None:
        self._epoch += 1
        self._retire_guide_hint()
        self._allow_actions = False
        self._guide_waiting = self._guide_voice_only = False
        while not self._guide_queue.empty():self._guide_queue.get_nowait()
        self.assistant.stop()
        while not self._text_queue.empty():
            self._text_queue.get_nowait()
        while not self._local_text.empty():
            self._local_text.get_nowait()
        self._asked_at = None
        self._expect_speech = False
        self.feed.suspend()
        if not self.muted and self._session is not None and self.feed.continuous:
            self.feed.wake()
        self.publish_state()
        self._on_status("Stopped")

    def _config(self) -> types.LiveConnectConfig:
        return types.LiveConnectConfig(
            response_modalities=["AUDIO"],
            realtime_input_config=(types.RealtimeInputConfig(
                automatic_activity_detection=types.AutomaticActivityDetection(silence_duration_ms=560))
                if self.settings.live_model == "gemini-live-1" and getattr(self, "_fast_vad", True) else None),
            system_instruction=system_prompt(self.settings.talk) +
            ("\nSpoken delivery only: retain Puck's warm, energetic personality. When the user speaks Russian, "
             "reply in natural standard Russian (ru-RU), with clear native Russian pronunciation, stress and grammar. "
             "Do not imitate foreign accents or switch to Ukrainian or Belarusian unless the user specifically asks. "
             "Keep English names and terminology intact. This is a speech preference only." if in_beta() else ""),
            output_audio_transcription=types.AudioTranscriptionConfig(),
            input_audio_transcription=types.AudioTranscriptionConfig(),
            tools=voice_tools(self.non_blocking, explicit_blocking=self.settings.live_model == "gemini-live-1"),
            speech_config=types.SpeechConfig(
                voice_config=types.VoiceConfig(
                    prebuilt_voice_config=types.PrebuiltVoiceConfig(voice_name=self.settings.voice))),
            session_resumption=types.SessionResumptionConfig(handle=self._resume_handle),
            context_window_compression=types.ContextWindowCompressionConfig(sliding_window=types.SlidingWindow()),
        )

    def _client(self):
        version = "v1alpha" if self.settings.live_model == "gemini-3.1-flash-live-preview" else "v1beta"
        return genai.Client(api_key=self.settings.api_key, http_options={"api_version": version})

    async def run(self) -> None:
        """Own the hardware separately, so reconnecting never opens a second mic."""
        import sounddevice as sd

        self._loop = asyncio.get_running_loop()
        client = self._client()
        if self.island is not None:
            self.publish_state()
            await self.island.start()
        probes = asyncio.create_task(self.health.run_probes())
        self._local_worker = asyncio.create_task(self._direct_text())
        try:
            while True:
                stream = None
                try:
                    self.player.start()
                    from hallflame.voice.audio_input import open_input_stream
                    stream = open_input_stream(sd, IN_RATE, CHUNK, self._mic_callback)
                    stream.start()
                    await self.serve(client, stream)
                    return
                except (sd.PortAudioError, OSError, RuntimeError) as exc:
                    log.warning("Audio device restart: %s", type(exc).__name__)
                    self._on_status("Error: reconnecting the audio device…")
                finally:
                    if stream is not None:
                        with contextlib.suppress(Exception):
                            stream.close()
                    with contextlib.suppress(Exception):
                        self.player.close()
                await asyncio.sleep(2)
        finally:
            self._loop = None
            probes.cancel()
            self._local_worker.cancel()
            await asyncio.gather(probes, self._local_worker, return_exceptions=True)
            if self.island is not None:
                await self.island.close()
            await self.assistant.shutdown()
            await client.aio.aclose()
            client.close()

    async def serve(self, client, stream=None) -> None:
        """Connection supervisor. A handshake alone does not reset backoff."""
        self._loop = asyncio.get_running_loop()
        attempt = invalid = quota_streak = 0
        connected_once = False
        while True:
            self._phase = "connecting"
            self.publish_state()
            started = None
            quota = False
            resumed = bool(self._resume_handle)
            delay = RECONNECT_DELAYS[min(attempt, len(RECONNECT_DELAYS) - 1)]
            try:
                async with asyncio.timeout(OPEN_TIMEOUT) as handshake:
                    async with client.aio.live.connect(model=self.settings.live_model,
                                                       config=self._config()) as session:
                        if getattr(session, "setup_complete", True) is None:
                            raise LiveStall("setup_missing")
                        handshake.reschedule(None)
                        started = time.monotonic()
                        connected_once = True
                        self.health.session_up()
                        log.info("Live open: %s / %s, resumed=%s, async_tools=%s",
                                 self.settings.live_model, self.settings.voice, resumed, self.non_blocking)
                        self._on_status("Ready")
                        await self._run_session(session, stream)
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                reason = _reason(exc)
                if reason == "device":
                    raise RuntimeError("audio device disconnected") from None
                code = getattr(exc, "code", None) or getattr(getattr(exc, "rcvd", None), "code", None)
                log.warning("Live closed: %s, code=%s, up_s=%.1f", reason, code if isinstance(code, int) else "-",
                            time.monotonic() - started if started else 0)
                self._phase = "offline"
                self.publish_state()
                if is_bad_key(exc):
                    self._on_status("Error: Gemini rejected the key")
                    self._on_bad_key()
                    return
                detail = str(exc).casefold()
                quota = code in (429, 1013) or "quota" in detail or "resource_exhausted" in detail or "resource exhausted" in detail
                if quota:
                    # No replay, no extra session or provider/key rotation during quota exhaustion.
                    self._resume_handle = None
                elif self._fast_vad and any(k in detail for k in ("silence_duration", "silenceduration", "activity_detection", "activitydetection")):
                    self._fast_vad = False
                    self._resume_handle = None
                elif self.non_blocking and "behavior" in detail:
                    self.non_blocking = False
                    self._resume_handle = None
                elif resumed and (started is None or time.monotonic() - started < 8 or code in (1007, 1008)):
                    self._resume_handle = None
                elif code == 1007 and not any(s in str(exc).casefold() for s in (
                        "key expired", "key not valid", "model not found", "not supported for")):
                    # A dropped session can briefly invalidate setup on the Live service.
                    # Never replay a turn or resume a checkpoint after this error.
                    self._resume_handle = None
                    if started and time.monotonic() - started > 15:
                        invalid = 0
                    invalid += 1
                    if invalid == 3 and self.non_blocking:
                        self.non_blocking = False
                    if invalid >= 5:
                        if not connected_once:
                            self._on_status("Error: Live configuration rejected. Check model and access.")
                            return
                        delay = 60
                    else:
                        delay = max(delay, min(8, 2 ** (invalid-1)))
                elif code in (1007, 1008, 400, 401, 403, 404):
                    self._on_status("Error: Live configuration rejected. Check the voice model and access.")
                    return
                # A resumption handle is safe only at a completed, inactive turn.
                # Never re-submit requests on reconnect, including in-flight tool calls.
                if reason != "go_away" and (not self._clean_turn or not started):
                    self._resume_handle = None
                if quota:
                    quota_streak += 1
                    retry = re.search(r"retry (?:in|after)\s+(\d+(?:\.\d+)?)\s*(ms|seconds?|s|minutes?|m|hours?|h)?", detail)
                    if retry:
                        unit = retry[2] or "s"
                        multiplier = 0.001 if unit == "ms" else 60 if unit.startswith("m") else 3600 if unit.startswith("h") else 1
                        delay = max(1, float(retry[1]) * multiplier + 0.5)
                    elif "per day" in detail or "daily" in detail:
                        delay = 900
                    else:
                        delay = min(600, 60 * 2 ** min(quota_streak - 1, 4))
                else:
                    if reason == "go_away":
                        delay = 0.1
                    if started is not None and time.monotonic() - started >= 30:
                        attempt = invalid = quota_streak = 0
                        delay = min(delay, RECONNECT_DELAYS[0]) if delay < 60 else delay
                    else:
                        attempt += 1
            finally:
                self.health.session_down()
            self._on_status(f"Error: Gemini quota. Retrying in {delay:.0f}s; local text commands available." if quota else "Reconnecting:" if delay < 60 else f"Error: Live unavailable. Retrying in {delay:.0f}s.")
            await asyncio.sleep(delay)

    def _clear_media(self):
        self._retire_guide_hint()
        with self._mic_lock:
            self._mic.clear()
            self._dropped = 0
        self._mic_ready.clear()
        self._hushed = self._reply_audio = self._expect_speech = False
        self._asked_at = None
        self._audio_progress = None
        self._caption = self._heard = self.assistant.user_words = ""
        self._guide_waiting = self._guide_voice_only = False
        while not self._guide_queue.empty():self._guide_queue.get_nowait()
        self.feed.suspend()
        self.player.flush()
        self.echo.new_reply()
        self._on_level(0.0)
        self._on_caption("")
        self._set_voice_state("listening")

    async def _run_session(self, session, stream=None) -> None:
        self._clear_media()
        self._cancelled.clear()
        self._clean_turn = False
        self._allow_actions = not self._resume_handle
        self._hushed = not self._allow_actions
        self._jobs = asyncio.Queue(maxsize=16)
        self._session, self._wire = session, LiveTransport(session)
        if not self.muted:
            self.feed.wake()
            if self.feed.enabled: log.info("Continuous screen observation active")
        self.publish_state()
        wire = self._wire
        tasks = [asyncio.create_task(c) for c in (
            self._receive(session), self._send_mic(wire), self._typed(wire), self._tools(session),
            self._guide_speaker(wire), self.feed.run(wire), wire.monitor(), wire.failure(), self._watch(stream))]
        try:
            done, _ = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
            for task in tasks:
                if task in done:
                    task.result()
            raise LiveStall("stream_ended")
        finally:
            wire.shutdown()
            self._session = self._wire = None
            self._phase = "connecting"
            self.publish_state()
            if (self._reply_audio or self._asked_at or self._active or self._long or not self._jobs.empty()
                    or self.assistant.busy or self.assistant.agent.task_running or not self._clean_turn):
                self._clean_turn = False
                self._resume_handle = None
            self._stop_if_running()
            self._epoch += 1
            self._active = self._long = None
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
            wire.report()
            self._clear_media()
            while not self._text_queue.empty():
                self._text_queue.get_nowait()

    def _stop_if_running(self):
        if self.assistant.agent.task_running or self.assistant.busy:
            self.assistant.stop()
            self._resume_handle = None

    async def _watch(self, stream):
        while True:
            await asyncio.sleep(0.25 if self._reply_audio or self.muted and self.player.playing else 1)
            self.publish_state()
            if stream is not None and (not stream.active or not self.player._stream.active
                                       or time.monotonic() - self._last_mic_at > 4):
                raise LiveStall("device")
            if (self._audio_progress and time.monotonic() - self._audio_progress > 8
                    and not self.player.playing and not self.assistant.agent.task_running):
                self._resume_handle = None
                raise LiveStall("audio_stalled")
            if (self._asked_at and time.monotonic() - self._asked_at > 16
                    and not self.assistant.agent.task_running and not self.player.playing):
                self._resume_handle = None
                raise LiveStall("reply_timeout")

    def _mic_callback(self, indata, _frames, _time, _status) -> None:
        """PortAudio thread: bounded copy and one wakeup, no DSP or Qt calls."""
        now = self._last_mic_at = time.monotonic()
        if self._muted or self._session is None:
            return
        with self._mic_lock:
            wake = not self._mic
            if len(self._mic) == self._mic.maxlen:
                self._dropped += 1
            self._mic.append((self._epoch, now, bytes(indata)))
        if wake:
            self._post(self._mic_ready.set)

    async def _send_mic(self, wire) -> None:
        streaming = False
        while True:
            await self._mic_ready.wait()
            self._mic_ready.clear()
            if self._muted and streaming:
                await wire.send_realtime_input(audio_stream_end=True)
                streaming = False
            while True:
                with self._mic_lock:
                    if not self._mic:
                        break
                    epoch, at, raw = self._mic.popleft()
                    dropped, self._dropped = self._dropped, 0
                wire.counts["dropped"] += dropped
                if self._muted or epoch != self._epoch or time.monotonic() - at > MAX_MIC_AGE:
                    wire.counts["dropped"] += 1
                    continue
                samples = np.frombuffer(raw, dtype=np.int16).astype(np.float32)
                level = float(np.sqrt(np.mean(samples * samples))) if samples.size else 0.0
                wire.counts["mic_signal"] += int(level > 45)
                wire.counts["mic_rms_max"] = max(wire.counts["mic_rms_max"], round(level))
                chunk = self.echo.filter(raw, level)
                playing = self.echo.speaking and not self.echo.barged_in
                if not playing and level > 250:
                    self._last_signal = at
                meter=0.0 if playing or level < 45 else level / 6000.0
                if meter or self._last_level:
                    self._on_level(meter)
                self._last_level=meter
                self._set_voice_state("speaking" if playing else "listening")
                frame = types.Blob(data=chunk, mime_type=f"audio/pcm;rate={IN_RATE}")
                sent = await wire.send("audio", lambda: wire.session.send_realtime_input(audio=frame),
                                       valid=lambda: (not self._muted and epoch == self._epoch and
                                                      time.monotonic() - at <= MAX_MIC_AGE))
                if sent:
                    streaming = True
                await asyncio.sleep(0)  # let inbound control frames run even when the socket is writable

    async def _typed(self, wire) -> None:
        while True:
            text = await self._text_queue.get()
            epoch = self._epoch
            self._new_request(text)
            if not self.muted:
                self.feed.wake()
            await wire.send("typed", lambda: wire.session.send_realtime_input(text=text),
                            valid=lambda: epoch == self._epoch)

    def _new_request(self, words: str, new=True):
        if new:
            self._guide_voice_only=False
            self._guide_waiting=False
            self._memory_turn += 1
            self._memory_claimed={x for x in self._memory_claimed if x>=self._memory_turn-8}
        self._clean_turn = False
        self.assistant.user_words = words
        self._asked_at = time.monotonic()
        self._allow_actions = True
        self._expect_speech = True
        self.publish_state()

    async def _receive(self, session) -> None:
        while True:
            received = False
            async for msg in session.receive():
                received = True
                await self._handle(session, msg)
            if not received:
                raise LiveStall("receive_eof")
            await asyncio.sleep(0)

    async def _handle(self, session, msg) -> None:
        update = msg.session_resumption_update
        if update:
            if update.resumable is False:
                self._resume_handle = None
            elif update.new_handle:
                self._resume_handle = update.new_handle
        if msg.go_away:
            raise LiveStall("go_away")
        cancel = msg.tool_call_cancellation
        if cancel and cancel.ids:
            self._cancelled.update(cancel.ids)
            if self._active in cancel.ids or self._long in cancel.ids:
                self.assistant.stop()
            log.info("Server cancelled %d call(s)", len(cancel.ids))

        sc = msg.server_content
        if sc and sc.interrupted:
            self._audio_progress = None
            self.player.flush()
            self._reply_audio = False
            self._caption = ""
            self.echo.new_reply()
            self._hushed = False
        if sc and sc.input_transcription and sc.input_transcription.text:
            if not self._muted:
                self.feed.wake()
            fresh=not self._heard
            if fresh and self._last_signal:
                log.info("Live ASR since last signal_ms=%d", (time.monotonic() - self._last_signal)*1000)
            self._heard = (self._heard + sc.input_transcription.text)[-4096:]
            words = self._heard.strip()
            self._new_request(words,new=fresh)
            if STOP.fullmatch(words):
                self.hush()
                self._stop()
            if self._guide_next_turn==self._memory_turn:
                self._allow_actions=False
                self._guide_waiting=True
            elif self._request_guide_next(words):
                self._on_status("Проверяю следующий шаг…")
            self._on_caption(f'You: "{words}"')

        data = msg.data
        # Live sometimes chooses a verbal tutorial without calling a tool.
        # At its response boundary we have the user's transcript. Consume
        # that turn once, in read-only mode, before any audio or action.
        if (self._heard and self._visual_turn != self._memory_turn and self._allow_actions
                and (data or msg.tool_call or (sc and (sc.output_transcription or sc.turn_complete)))
                and visual.requested(self._heard) and not self._local_text.full()):
            self._visual_turn = self._memory_turn
            self._allow_actions = False
            self._guide_waiting = True
            self.hush()
            self._local_text.put_nowait((self._epoch, self._heard.strip()))
        if self._asked_at is not None and (data or msg.tool_call or (sc and sc.output_transcription)):
            self.health.reply(time.monotonic() - self._asked_at)
            self._asked_at = None
            self._on_ack("received")
        if self._guide_voice_only and sc and sc.output_transcription and sc.output_transcription.text:
            self._caption = (self._caption + sc.output_transcription.text)[-4096:]
        if self._guide_voice_only and not self._guide_waiting and not (sc and sc.interrupted):
            self._guide_audio(data)
            if data:
                self._expect_speech = False
                self._reply_audio = True
        elif data and not (sc and sc.interrupted) and not self._guide_waiting and not self._active_guide():
            if not self._reply_audio and self._expect_speech and self._allow_actions:
                self._hushed = False
                self.echo.new_reply()
            self._expect_speech = False
            self._audio_progress = time.monotonic()
            self._reply_audio = True
            if not self._hushed and not self.echo.barged_in:
                self.player.write(data)
                self.publish_state()
                self._wire.counts["played"] += 1
        if (sc and sc.output_transcription and sc.output_transcription.text
                and not self._guide_voice_only and not self._guide_waiting and not self._active_guide()):
            self._caption = (self._caption + sc.output_transcription.text)[-4096:]
            self._on_caption(f"hallflame: {self._caption.strip()}")
        if msg.tool_call:
            calls = msg.tool_call.function_calls or ()
            if any(fc.name == "stop_task" for fc in calls) and not self._guide_voice_only and self._guide_next_turn!=self._memory_turn and self._visual_turn!=self._memory_turn:
                self._stop()
            for fc in calls:
                if fc.id and fc.id in self._seen:
                    continue
                if fc.id:
                    self._seen.append(fc.id)
                if self._jobs.full():
                    self._stop()
                    raise LiveStall("tool_backlog")
                self._jobs.put_nowait((self._epoch, fc, self.assistant.user_words, self._allow_actions,self._memory_turn))
        if sc and sc.turn_complete:
            if self._guide_voice_only and self._hint_verified:
                # Do not let a later unsolicited audio turn reuse the match.
                self._guide_waiting = True
            self._wire.counts["turn"] += 1
            self._clean_turn = not sc.interrupted and not self._active and not self._long and self._jobs.empty()
            self._audio_progress = None
            self._asked_at = None
            self._expect_speech = False
            self._reply_audio = False
            self.publish_state()
            self._caption = self._heard = ""
            self._hushed = False
            self.echo.new_reply()

    async def _tools(self, session) -> None:
        """Drain calls in order without ever suspending the WebSocket reader."""
        while True:
            epoch, fc, words, allowed, memory_turn = await self._jobs.get()
            if fc.id in self._cancelled:
                continue
            reply = self._replier(session, fc)
            if (fc.name in ("click_on", "click_mark", "press_keys", "type_in", "type_here", "do_task")
                    and re.match(r"(?i)^\s*(?:сколько будет|ответь (?:одним словом|голосом)|просто скажи)\b", words)
                    and not re.search(r"(?i)\b(?:нажми|открой|набери|введи|покажи|в калькуляторе)\b", words)):
                await reply("blocked: verbal question only. Answer aloud without operating the computer.")
                continue
            if memory_turn == self._visual_turn:
                if self._wire is not None:
                    response = types.FunctionResponse(id=fc.id, name=fc.name, response={"result": "Local guide is handling this request. Remain silent."})
                    if self.non_blocking and fc.name in LONG_TOOLS:
                        response.scheduling = types.FunctionResponseScheduling.SILENT
                    await self._wire.send("tool", lambda: session.send_tool_response(function_responses=[response]),
                                          valid=lambda: self._session is session and epoch == self._epoch)
                continue
            if epoch != self._epoch or self._guide_voice_only or memory_turn==self._guide_next_turn or (not allowed and fc.name != "stop_task"):
                await reply("cancelled: no action. Wait for the next user request.")
                continue
            self._active = fc.id
            self.publish_state()
            if fc.name in LONG_TOOLS:
                self._long = fc.id
            self.assistant.user_words = words
            try:
                if fc.name == "inspect_screen":
                    wire = self._wire
                    result = await self.feed.inspect(wire, valid=lambda: wire is not None and self._session is session and self._epoch == epoch and self._memory_turn == memory_turn and fc.id not in self._cancelled and not self.muted)
                    await reply(result)
                    continue
                if fc.name=="do_task" and dict(getattr(fc,"args",None) or {}).get("mode")=="guide":
                    self._guide_waiting=True
                    self.hush()
                route=None
                router=getattr(self.assistant,"memory_route",None)
                if router and words.strip() and fc.name not in ("stop_task","add_to_task"):
                    route=await asyncio.to_thread(router,words)
                if route and fc.name=="do_task" and dict(getattr(fc,"args",None) or {}).get("mode")=="guide" and route[0]=="run":
                    route=None  # a request for guidance must never replay desktop actions
                if route:
                    if memory_turn in self._memory_claimed:
                        await reply("saved request already handled; no second action")
                    else:
                        self._memory_claimed.add(memory_turn)
                        await self.assistant.handle("memory",{"route":route},reply)
                else:
                    await self.assistant.handle(fc.name, dict(fc.args or {}), reply)
            finally:
                self._active = None
                self.publish_state()

    def _replier(self, session, fc):
        long_running = self.non_blocking and fc.name in LONG_TOOLS
        replied = False

        async def reply(result: str) -> None:
            nonlocal replied
            if replied:
                return
            replied = True
            if self._long == fc.id:
                self._long = None
                self.publish_state()
            wire = self._wire
            if wire is None or self._session is not session or fc.id in self._cancelled:
                # Never turn a tool result into a new user instruction.
                return
            if fc.name=="do_task" and dict(getattr(fc,"args",None) or {}).get("mode")=="guide" and not self._active_guide():
                self._guide_waiting=False
                self._guide_voice_only=False
                self._hushed=False
            response = types.FunctionResponse(id=fc.id, name=fc.name, response={"result": result})
            if long_running:
                quiet = self.settings.talk == "silent" and result.startswith("done")
                response.scheduling = (types.FunctionResponseScheduling.SILENT if quiet
                                       else types.FunctionResponseScheduling.WHEN_IDLE)
                if not self.muted: self.feed.poke()
            await wire.send("tool", lambda: session.send_tool_response(function_responses=[response]),
                            valid=lambda: self._session is session and fc.id not in self._cancelled)
        return reply

    def _set_voice_state(self, state: str) -> None:
        if state != self._voice_state:
            self._voice_state = state
            self._on_voice_state(state)
            self.publish_state()
