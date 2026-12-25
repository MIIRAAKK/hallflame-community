import asyncio
from types import SimpleNamespace
from hallflame.voice.screenfeed import ScreenFeed

def test_continuous_screen_wake_persists_and_mute_stops():
    feed=ScreenFeed(SimpleNamespace(task_running=False), continuous=True)
    assert feed._active_until==float("inf")
    feed.suspend()
    assert feed._active_until==0 and not feed._ready.is_set()
    feed.wake()
    assert feed._active_until==float("inf") and feed._ready.is_set()
    feed.suspend()
    assert not feed._ready.is_set()

def test_disabled_screen_does_not_resume():
    feed=ScreenFeed(SimpleNamespace(task_running=False), enabled=False, continuous=True)
    feed.suspend()
    feed.wake()
    assert not feed._ready.is_set()
