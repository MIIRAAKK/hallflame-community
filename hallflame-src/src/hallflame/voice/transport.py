"""One bounded writer per Live connection, plus content-free health counters."""
from __future__ import annotations

import asyncio
import logging
import time
from collections import Counter
from collections.abc import Callable

log = logging.getLogger(__name__)
SEND_TIMEOUT = 4.0
PING_INTERVAL = 10.0
PING_TIMEOUT = 7.0
REPORT_INTERVAL = 30.0


class LiveStall(TimeoutError):
    def __init__(self, stage: str):
        super().__init__(stage)
        self.stage = stage


class LiveTransport:
    """Serialize all SDK writes. Each producer may have at most one pending send.

    No FIFO of JPEGs. One waiting audio write, at most one frame and one typed
    turn compete for the lock. A timed-out send invalidates this whole socket.
    """
    def __init__(self, session):
        self.session = session
        self._lock = asyncio.Lock()
        self._failed = asyncio.Event()
        self.closed = False
        self.reason = "write"
        self.counts = Counter()
        self.worst_lag = self.worst_write = self.ping_ms = 0
        self._last_report = time.monotonic()

    def shutdown(self) -> None:
        self.closed = True

    async def failure(self):
        await self._failed.wait()
        raise LiveStall(self.reason)

    async def send(self, kind: str, operation: Callable, *, valid=lambda: True) -> bool:
        async with self._lock:
            if self.closed or not valid():
                return False
            started = time.monotonic()
            try:
                async with asyncio.timeout(SEND_TIMEOUT):
                    await operation()
            except Exception as exc:
                self.reason = kind + ("_timeout" if isinstance(exc, TimeoutError) else "_error")
                self.closed = True
                self._failed.set()
                # The failing task can be a background planner. The supervisor
                # observes failure() even when that task has no direct waiter.
                return False
            finally:
                self.worst_write = max(self.worst_write, round((time.monotonic() - started) * 1000))
            self.counts[kind] += 1
            return True

    async def send_realtime_input(self, **kwargs):
        return await self.send(next(iter(kwargs)), lambda: self.session.send_realtime_input(**kwargs))

    async def send_client_content(self, **kwargs):
        return await self.send("context", lambda: self.session.send_client_content(**kwargs))

    def report(self) -> None:
        log.info("Live stats: audio_in=%d audio_out=%d drops=%d frames=%d tools=%d turns=%d "
                 "loop_max_ms=%d send_max_ms=%d ping_ms=%d mic_signal_frames=%d mic_rms_max=%d",
                 self.counts["audio"], self.counts["played"], self.counts["dropped"],
                 self.counts["video"], self.counts["tool"], self.counts["turn"],
                 self.worst_lag, self.worst_write, self.ping_ms,
                 self.counts["mic_signal"], self.counts["mic_rms_max"])
        self._last_report = time.monotonic()
        self.worst_lag = self.worst_write = 0
        self.counts.clear()

    async def monitor(self) -> None:
        """Measure loop delays separately from network round-trips.

        google-genai 3.12 exposes no ping method. Use the underlying websockets
        connection only when present. Keep the SDK's own heartbeat enabled too.
        """
        ping = getattr(getattr(self.session, "_ws", None), "ping", None)
        next_ping = time.monotonic() + PING_INTERVAL
        while True:
            start = time.monotonic()
            await asyncio.sleep(0.25)
            now = time.monotonic()
            self.worst_lag = max(self.worst_lag, round((now - start - 0.25) * 1000))
            if callable(ping) and now >= next_ping:
                try:
                    async with asyncio.timeout(PING_TIMEOUT):
                        pong = await ping()
                        self.ping_ms = round(1000 * await pong)
                except TimeoutError:
                    raise LiveStall("pong_timeout") from None
                next_ping = time.monotonic() + PING_INTERVAL
            if now - self._last_report >= REPORT_INTERVAL:
                self.report()
