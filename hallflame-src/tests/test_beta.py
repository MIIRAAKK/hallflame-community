"""Regression tests: no real audio devices, screen capture, account or API calls."""
import asyncio
import logging
import time
from types import SimpleNamespace as Ns

import pytest

from hallflame.config import Settings
from hallflame.voice import live, transport


def assistant():
    from threading import Event
    a = Ns(agent=Ns(task_running=False, cancel=Event()), busy=False, user_words="")
    a.stop = a.agent.cancel.set
    return a


def voice():
    return live.LiveVoice(Settings("stub", screen_feed=False), assistant())


def msg(**values):
    return Ns(**dict(dict(server_content=None, data=None, tool_call=None, tool_call_cancellation=None,
                          go_away=None, session_resumption_update=None), **values))


def test_slow_action_does_not_hold_socket_reader():
    async def run():
        v = voice()
        ready = asyncio.Event()
        async def handle(*args):
            ready.set()
            await asyncio.Future()
        v.assistant.handle = handle
        class S:
            async def receive(self):
                yield msg(tool_call=Ns(function_calls=[Ns(id="a", name="open_app", args={})]))
                await ready.wait()
                yield msg(tool_call_cancellation=Ns(ids=["a"]))
                yield msg(go_away=True)
        with pytest.raises(transport.LiveStall, match="go_away"):
            await asyncio.wait_for(v._run_session(S()), .8)
        assert v.assistant.agent.cancel.is_set() and v._session is None
    asyncio.run(run())


def test_writes_are_serial_and_stuck_writes_fail_closed(monkeypatch):
    async def run():
        w = transport.LiveTransport(None)
        current = 0
        async def send():
            nonlocal current
            current += 1
            assert current == 1
            await asyncio.sleep(.002)
            current -= 1
        assert all(await asyncio.gather(*(w.send("audio", send) for _ in range(20))))
        monkeypatch.setattr(transport, "SEND_TIMEOUT", .02)
        assert not await w.send("video", lambda: asyncio.sleep(1))
        with pytest.raises(transport.LiveStall, match="video_timeout"):
            await w.failure()
        assert not await w.send("tool", send)
    asyncio.run(run())


def test_only_current_audio_crosses_session_and_mute_boundaries():
    async def run():
        v = voice()
        v._loop = asyncio.get_running_loop()
        v._session = object()
        for i in range(50):
            v._mic_callback(bytes([i])*1600, 800, None, None)
        assert len(v._mic) == live.MAX_AUDIO_FRAMES and v._mic[0][2][0] == 40
        v.muted = True
        assert not v._mic
        v.muted = False
        v.player.write(bytes(1600))
        v.hush()
        v._wire = transport.LiveTransport(v._session)
        await v._handle(v._session, msg(data=bytes(320)))
        assert not v.player.pending_seconds
        v._mic_callback(bytes(1600), 800, None, None)
        v._clear_media()
        assert not v._mic and not v._hushed
    asyncio.run(run())


def test_clean_reconnect_after_disconnect_and_goaway(monkeypatch):
    from contextlib import asynccontextmanager
    async def run():
        monkeypatch.setattr(live, "RECONNECT_DELAYS", (.001,))
        v = voice()
        handles = []
        @asynccontextmanager
        async def connect(*, model, config):
            handles.append(config.session_resumption.handle)
            yield Ns(setup_complete=True)
        async def session(*_):
            if len(handles)==1:
                v._resume_handle="handle"
                raise transport.LiveStall("go_away")
            if len(handles)==2:
                raise ConnectionResetError()
            raise asyncio.CancelledError()
        v._run_session=session
        with pytest.raises(asyncio.CancelledError):
            await v.serve(Ns(aio=Ns(live=Ns(connect=connect))))
        assert handles == [None,"handle",None]
    asyncio.run(run())


def test_read_only_original_and_no_paid_fallback(tmp_path,monkeypatch):
    from hallflame import config
    from hallflame.agent.backends import make_backend, PlanError
    monkeypatch.setenv("APPDATA",str(tmp_path))
    monkeypatch.setenv("HALLFLAME_CHATGPT_BETA","1")
    monkeypatch.setenv("OPENAI_API_KEY","must_not_be_used")
    monkeypatch.delenv("GEMINI_API_KEY",raising=False)
    monkeypatch.delenv("HALLFLAME_OPENAI_BASE_URL",raising=False)
    source=tmp_path / "hallflame" / ".env"
    source.parent.mkdir()
    original="GEMINI_API_KEY=test-only\nHALLFLAME_PLANNER=auto\n"
    source.write_text(original)
    s=Settings.load()
    assert s.planner_provider=="chatgpt" and s.voice=="Puck" and s.live_model=="gemini-live-1"
    assert s.openai_api_key!="must_not_be_used"
    with pytest.raises(PlanError):
        make_backend(s)
    config.save_user_setting("GEMINI_API_KEY","other-test")
    assert source.read_text()==original and config.user_env_file()!=source


def test_russian_safety_and_confirm():
    from hallflame.safety.intent import blocked
    from hallflame.safety.gate import needs_approval
    assert blocked("нажми Бета и подтверди", "click", {}, "Подтвердить")
    assert not blocked("затем нажми «Подтвердить»", "click", {}, "Подтвердить")
    assert not blocked("нажми кнопку подтверждения", "click", {}, "Подтвердить")
    assert blocked("не нажимай кнопку подтверждения", "click", {}, "Подтвердить")
    assert blocked("не закрывай", "hotkey", {"keys":"ctrl+w"})
    assert blocked("не сохраняй", "hotkey", {"keys":"ctrl+s"})
    assert needs_approval("click", {}, "Отправить")
    assert needs_approval("open_app", {"name":r"C:\Windows\System32\cmd.exe"})


def test_cancel_before_action_or_done():
    from hallflame.agent.planner import Planner
    from hallflame.agent.backends import Turn,ToolCall
    from test_brain import FakeAgent
    async def run():
        a=FakeAgent()
        async def plan(_):
            a.cancel.set()
            return Turn("model",tool_calls=[ToolCall("x","click",{}),ToolCall("d","done",{"success":True})])
        p=Planner(a,Ns(next_actions=plan))
        assert (await p.run("test")).startswith("cancelled")
        assert not a.calls and not a.task_running
    asyncio.run(run())


def test_log_redaction():
    from hallflame.__main__ import SafeFormatter
    record=logging.makeLogRecord({"msg":"Bearer test-only?key=secret "+("f"*64)})
    result=SafeFormatter().format(record)
    assert "test-only" not in result and "secret" not in result and "f"*64 not in result
