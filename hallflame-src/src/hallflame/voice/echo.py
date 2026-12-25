"""Speaker playback you can cut off instantly, plus echo handling that still lets you interrupt.

- Player: hallflame's voice goes into a buffer that's played by an audio callback, so `flush()`
  silences it immediately (no waiting for queued audio).
- EchoGuard: while hallflame speaks, the mic is replaced with silence so it doesn't hear itself
  through the speakers... unless you *barge in*: if the mic gets clearly louder than the echo
  level it has learned (your voice right at the mic), playback stops and your audio goes through,
  so Gemini hears you and stops talking. Pressing Esc once or clicking the flame also hushes it.
"""

from __future__ import annotations

import math
import logging
import threading
import time
from collections import deque

import numpy as np

TAIL_SECONDS = 0.3        # room echo after playback ends
BARGE_RATIO = 2.6         # mic must be this much louder than the learned echo level...
BARGE_MIN_RMS = 900.0     # ...and at least this loud (int16 RMS) ...
BARGE_CHUNKS = 5          # 250 ms at 50 ms per chunk
MAX_PLAYBACK_SECONDS = 60


class Player:
    """int16 mono playback with an instantly flushable buffer."""

    def __init__(self, rate: int = 24_000):
        self.rate = rate
        self._buf = deque()
        self._bytes = 0
        self._lock = threading.Lock()
        self._stream = None
        self._on_play = None
        self.last_audio = 0.0  # monotonic time audio was last played
        self._level = 0.0      # loudness of what's playing, 0..1 (the flame's "speaking" wave)
        self._level_at = 0.0

    def start(self) -> None:
        import sounddevice as sd

        params = dict(samplerate=self.rate, channels=1, dtype="int16", callback=self._callback, blocksize=0)
        try:
            host = next(h for h in sd.query_hostapis() if "wasapi" in h["name"].casefold())
            output = host["default_output_device"]
            if output < 0:
                raise ValueError("No shared output")
            self._stream = sd.RawOutputStream(**params, device=output, latency=.045,
                                              extra_settings=sd.WasapiSettings(auto_convert=True))
            self._stream.start()
            logging.getLogger(__name__).info("WASAPI output latency_ms=%d", self._stream.latency * 1000)
            return
        except (StopIteration, AttributeError, ValueError, TypeError, RuntimeError, OSError, sd.PortAudioError):
            self.close()
        self._stream = sd.RawOutputStream(**params)
        try:
            self._stream.start()
        except Exception:
            self.close()
            raise

    def close(self) -> None:
        if self._stream is not None:
            stream, self._stream = self._stream, None
            try:
                stream.abort()
            finally:
                stream.close()

    def write(self, data: bytes, *, on_play=None) -> None:
        with self._lock:
            if self._bytes + len(data) > self.rate * 2 * MAX_PLAYBACK_SECONDS:
                raise BufferError("speaker backlog")
            if data:
                if on_play:
                    self._on_play = on_play
                self._buf.append(memoryview(data))
                self._bytes += len(data)

    def flush(self) -> None:
        with self._lock:
            self._buf.clear()
            self._on_play = None
            self._bytes = 0
            self._level = 0.0

    @property
    def pending_seconds(self) -> float:
        with self._lock:
            return self._bytes / 2 / self.rate

    @property
    def playing(self) -> bool:
        return self.pending_seconds > 0 or time.monotonic() - self.last_audio < TAIL_SECONDS

    @property
    def level(self) -> float:
        """Loudness of hallflame's voice right now, 0..1 (fades to 0 when nothing plays)."""
        age = time.monotonic() - self._level_at
        return self._level if age < 0.15 else self._level * max(0.0, 1 - (age - 0.15) / 0.3)

    def _callback(self, outdata, frames, _time, _status) -> None:
        need = frames * 2
        pos = 0
        notify = None
        with self._lock:
            while self._buf and pos < need:
                part = self._buf[0]
                count = min(len(part), need - pos)
                outdata[pos:pos + count] = part[:count]
                if count == len(part):
                    self._buf.popleft()
                else:
                    self._buf[0] = part[count:]
                self._bytes -= count
                pos += count
            if pos:
                self.last_audio = time.monotonic()
                if self._on_play is not None:
                    samples = np.frombuffer(outdata, dtype=np.int16, count=pos // 2)
                    audible = np.flatnonzero(np.abs(samples) > 70)
                    if audible.size:
                        notify, self._on_play = self._on_play, None
                        delay = _time.outputBufferDacTime - _time.currentTime + int(audible[0]) / self.rate
        if notify is not None:
            notify(self.last_audio + max(0, min(.5, delay)))
        if pos < need:
            outdata[pos:] = bytes(need - pos)
        # The flame needs an approximate meter, not a full waveform analysis.
        if pos >= 2 and self.last_audio - self._level_at >= 0.033:
            samples = np.frombuffer(outdata, dtype=np.int16, count=pos // 2)[::8]
            loud = max(abs(int(samples.min())), abs(int(samples.max()))) / 12000
            self._level = min(1.0, max(loud, self._level * 0.8))
            self._level_at = self.last_audio


def rms(chunk: bytes) -> float:
    n = len(chunk) // 2
    if not n:
        return 0.0
    total = 0
    for i in range(0, n * 2, 2):
        v = int.from_bytes(chunk[i:i + 2], "little", signed=True)
        total += v * v
    return math.sqrt(total / n)


class EchoGuard:
    def __init__(self, enabled: bool = True, speaking=lambda: False, on_barge_in=lambda: None):
        self.enabled = enabled
        self._speaking = speaking        # callable: is hallflame's voice playing right now?
        self._on_barge_in = on_barge_in  # called once when the user talks over hallflame
        self._echo_level = 300.0         # learned loudness of hallflame's own voice at the mic
        self._loud = 0
        self._held: list[bytes] = []
        self.barged_in = False           # True from a barge-in until hallflame starts a new reply

    @property
    def speaking(self) -> bool:
        return self._speaking()

    def new_reply(self) -> None:
        """hallflame started a new spoken reply: guard the mic again."""
        self.barged_in = False
        self._held.clear()
        self._loud = 0

    def filter(self, chunk: bytes, level: float | None = None) -> bytes:
        """Return the chunk to send to Gemini: silence while hallflame talks, unless you barge in."""
        if not self.enabled or self.barged_in or not self._speaking():
            self._loud = 0
            self._held.clear()
            return chunk
        level = rms(chunk) if level is None else level
        if level > max(self._echo_level * BARGE_RATIO, BARGE_MIN_RMS):
            self._loud += 1
            self._held.append(chunk)
            if self._loud >= BARGE_CHUNKS:
                held, self._held = b"".join(self._held), []
                self._loud = 0
                self.barged_in = True
                self._on_barge_in()
                return held  # include the start of what you said, not just from detection onwards
        else:
            self._loud = 0
            self._held = []
            # learn the echo level (slowly) from what the mic hears while hallflame talks
            self._echo_level = 0.9 * self._echo_level + 0.1 * max(level, 50.0)
        return bytes(len(chunk))
