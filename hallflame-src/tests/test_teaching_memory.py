import asyncio
import pytest
from types import SimpleNamespace
from hallflame.agent.workflows import Store, Workflow, teaching_request, slug, safe_text, Recorder
from hallflame.agent.assistant import Assistant

def test_russian_distinct_memory(tmp_path):
    s=Store(tmp_path)
    assert slug("Учёба")!=slug("Музыка")
    s.save(Workflow("Учёба","Открой Блокнот"))
    s.save(Workflow("Музыка","Открой Spotify"))
    assert sorted(s.names())==["Музыка","Учёба"]
    assert s.load_exact("УЧЕБА").task=="Открой Блокнот"
    assert s.load_exact("Открой Spotify").name=="Музыка"
    assert s.load("нет") is None
    with pytest.raises(ValueError):s.save(Workflow("Пароль","Пароль 123"))
    assert teaching_request("Запомни, как начать учёбу: открой Блокнот")==("save","начать учёбу","открой Блокнот",False)
    assert teaching_request("запомни экран")==("save","","",True)
    assert teaching_request("вспомни")==("list","","",False)

def test_memory_instruction_and_snapshot(tmp_path):
    async def go():
        agent=SimpleNamespace(stopped=SimpleNamespace(is_set=lambda:False),task_running=False)
        async def observe(**_):
            return SimpleNamespace(jpeg=b"\xff\xd8test")
        agent.observe=observe
        a=Assistant(agent,SimpleNamespace(recorder=None),Store(tmp_path))
        got=[]
        async def reply(x):got.append(x)
        await a.handle("memory",{"route":teaching_request("Запомни, как работа: открой Блокнот")},reply)
        assert "Saved" in got[-1]
        assert a.memory_route("открой Блокнот")==("run","работа","",False)
        assert a.memory_route("выполни неизвестное") is None
        assert a.memory_route("как открыть Блокнот?") is None
        await a.handle("memory",{"route":teaching_request("запомни экран как тест: открой Блокнот")},reply)
        w=a.store.load_exact("тест")
        assert w.screen and (tmp_path/"screens"/w.screen).is_file()
        await a.handle("memory",{"route":teaching_request("вспомни тест")},reply)
        assert "открой Блокнот" in got[-1]
    asyncio.run(go())

def test_coordinate_step_replanned_not_blindly_replayed():
    r=Recorder(SimpleNamespace())
    r.start("Нажми на красный объект")
    r.record("click_at",{"x":50,"y":50},"clicked")
    r.finish(True)
    assert r.last_success and not r.last_success.steps


def test_english_teaching_phrases():
    assert teaching_request("Remember morning setup: open Notepad")==("save","morning setup","open Notepad",False)
    assert teaching_request("Remember screen")==("save","","",True)
    assert teaching_request("Save that as work")==("save","work","",False)
    assert teaching_request("Run morning setup")==("run","morning setup","",False)
    assert teaching_request("Memory")==("list","","",False)
