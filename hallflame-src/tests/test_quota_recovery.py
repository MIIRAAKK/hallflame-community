import asyncio
from contextlib import asynccontextmanager
from types import SimpleNamespace as NS

import pytest
from hallflame.voice import live
from hallflame.config import Settings
from test_brain import FakeAgent

class ApiError(Exception):
    def __init__(self, code, message):
        super().__init__(message)
        self.code = code

@pytest.mark.parametrize('message,expected', [
    ('quota', [60, 120, 240]),
    ('RESOURCE_EXHAUSTED', [60, 120, 240]),
    ('quota; retry in 12.5s', [12.5, 12.5, 12.5]),
])
def test_quota_retries_back_off_and_keep_local_available(monkeypatch, message, expected):
    async def run():
        v = live.LiveVoice(Settings('fake', screen_feed=False), NS(agent=FakeAgent(), busy=False))
        delays, statuses, handles = [], [], []
        v._on_status = statuses.append
        @asynccontextmanager
        async def connect(**kw):
            handles.append(kw['config'].session_resumption.handle)
            if len(handles) == 4:
                raise asyncio.CancelledError()
            raise ApiError(1011, message)
            yield
        async def sleep(delay):
            delays.append(delay)
        monkeypatch.setattr(live.asyncio, 'sleep', sleep)
        with pytest.raises(asyncio.CancelledError):
            await v.serve(NS(aio=NS(live=NS(connect=connect))))
        assert delays == pytest.approx(expected, abs=1)
        assert all('quota' in status.lower() for status in statuses)
        assert handles == [None] * 4
    asyncio.run(run())

def test_retry_after_is_not_shortened_by_long_session(monkeypatch):
    async def run():
        v = live.LiveVoice(Settings('fake', screen_feed=False), NS(agent=FakeAgent(), busy=False))
        clock, starts, delays = [100.], [], []
        monkeypatch.setattr(live, 'time', NS(monotonic=lambda: clock[0]))
        @asynccontextmanager
        async def connect(**kw):
            starts.append(kw['config'].session_resumption.handle)
            if len(starts) == 2:
                raise asyncio.CancelledError()
            yield NS(setup_complete=True)
        async def session(*args):
            clock[0] += 40
            raise ApiError(1011, 'quota; retry in 20s')
        async def sleep(delay):
            delays.append(delay)
        monkeypatch.setattr(live.asyncio, 'sleep', sleep)
        v._run_session = session
        with pytest.raises(asyncio.CancelledError):
            await v.serve(NS(aio=NS(live=NS(connect=connect))))
        assert delays[0] >= 20
    asyncio.run(run())