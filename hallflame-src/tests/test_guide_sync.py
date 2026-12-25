import asyncio,threading
from types import SimpleNamespace
from hallflame.agent.core import Agent
from hallflame.perception.uia import Snapshot, Element
from hallflame.voice.live import LiveVoice

def test_next_interrupts_wait_without_desktop(monkeypatch):
    async def go():
        agent=Agent(lambda _:None,lambda _:None)
        agent.mode="guide";agent.task_running=True
        observed=[]
        async def run(fn,*args):
            observed.append(fn.__name__)
            await asyncio.sleep(.01)
            return ("same", b"")
        agent._run=run
        try:
            task=asyncio.create_task(agent.call("wait_for_user",{"seconds":30}))
            await asyncio.sleep(.08)
            assert not task.done()
            assert agent.advance_guide()
            result=await asyncio.wait_for(task,.5)
            assert result.startswith("user explicitly requested next step")
            assert observed==["guide_fingerprint"]
        finally:agent._pool.shutdown(wait=True)
    asyncio.run(go())

def test_guide_marker_publishes_actual_label_once():
    async def go():
        agent=Agent(lambda _:None,lambda _:None)
        agent.mode="guide";agent.task_running=True
        agent._snapshot=Snapshot("App",[Element(1,"ButtonControl","Save",(1,1,100,100),None)])
        labels=[];agent.on_guide_hint=labels.append
        try:
            await agent.call("highlight",{"element_id":1,"label":"Нажми Save"})
            await agent.call("highlight",{"element_id":1,"label":"Нажми Save"})
            assert labels==["Нажми Save"]
            agent.advance_guide()
            await agent.call("highlight",{"element_id":1,"label":"Нажми Save"})
            assert labels==["Нажми Save","Нажми Save"]
        finally:agent._pool.shutdown(wait=True)
    asyncio.run(go())

def test_live_next_and_exact_hint_voice_without_action():
    async def go():
        agent=Agent(lambda _:None,lambda _:None)
        agent.mode="guide";agent.task_running=True
        v=object.__new__(LiveVoice)
        v.assistant=SimpleNamespace(agent=agent)
        v._epoch=3;v._memory_turn=4;v._guide_next_turn=-1;v._allow_actions=True
        v._guide_queue=asyncio.Queue(maxsize=1);v._muted=False
        v._guide_waiting=False;v._guide_voice_only=False
        v.player=SimpleNamespace(flush=lambda:None)
        v.echo=SimpleNamespace(new_reply=lambda:None,barged_in=False)
        v._on_caption=lambda _:None
        v._hushed=False
        assert v._request_guide_next("далее")
        assert agent._guide_next.is_set() and not v._allow_actions
        assert not v._request_guide_next("Открой Blender")
        v._publish_guide_hint("Нажми кнопку Apply")
        spoken=[]
        async def send_input(**kwargs):spoken.append(kwargs["text"])
        async def send(kind,operation,valid):
            assert kind=="guide_hint" and valid()
            await operation();return True
        wire=SimpleNamespace(session=SimpleNamespace(send_realtime_input=send_input),send=send)
        task=asyncio.create_task(v._guide_speaker(wire))
        try:
            await asyncio.sleep(.01)
            assert len(spoken)==1 and spoken[0].endswith("Нажми кнопку Apply")
            assert v._guide_voice_only and not v._allow_actions
        finally:
            task.cancel();await asyncio.gather(task,return_exceptions=True)
            agent._pool.shutdown(wait=True)
    asyncio.run(go())
