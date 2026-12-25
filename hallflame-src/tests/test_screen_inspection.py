import asyncio, io
from types import SimpleNamespace
from PIL import Image
from hallflame.voice.screenfeed import ScreenFeed
from hallflame.agent.tools import VOICE_DECLARATIONS

def test_explicit_visual_question_sends_fresh_frame_each_time():
    async def go():
        b=io.BytesIO()
        Image.new("RGB",(64,48),"blue").save(b,format="JPEG")
        snapshot=SimpleNamespace(window_title="Test",focused="Button",elements={})
        async def peek(): return snapshot,b.getvalue()
        sent=[]
        async def input(**kwargs): sent.append(kwargs["video"].data)
        async def send(kind,operation,valid):
            assert kind=="video"
            if not valid(): return False
            await operation()
            return True
        wire=SimpleNamespace(session=SimpleNamespace(send_realtime_input=input),send=send)
        feed=ScreenFeed(SimpleNamespace(task_running=False,peek=peek))
        assert "Window: Test" in await feed.inspect(wire)
        assert "Window: Test" in await feed.inspect(wire)
        assert len(sent)==2 and sent[0]==sent[1]
        assert "cancelled" in await feed.inspect(wire,valid=lambda:False)
        feed.enabled=False
        assert "disabled" in await feed.inspect(wire)
        assert len(sent)==2
    asyncio.run(go())

def test_screen_tool_is_declared():
    assert any(d["name"]=="inspect_screen" for d in VOICE_DECLARATIONS)
