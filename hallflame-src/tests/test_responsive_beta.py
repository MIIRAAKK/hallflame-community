"""Regressions observed on the Windows desktop, no credentials or captures in fixtures."""
import asyncio
from types import SimpleNamespace as NS

import pytest

from hallflame.agent import visual
from hallflame.agent.shortcuts import parse
from hallflame.agent.core import Agent
from hallflame.executor import actions, win32
from hallflame.perception.uia import Snapshot, Element
from hallflame.voice.live import LiveVoice
from hallflame.config import Settings


def test_visual_intent_does_not_execute_or_swallow_normal_commands():
    for text in ("Покажи, как открыть меню Edit", "Покажи кнопку «Семь»", "Где нажать?",
                 "Как в Блендере сделать шар?", "Куда мне кликнуть?", "Где находится меню Edit?"):
        assert visual.requested(text)
    for text in ("Сколько будет восемь плюс три?", "Открой Blender", "Далее", "запомни экран",
                 "Что сейчас играет в Spotify?", "Как открыть меню? Только словами", "Покажи память"):
        assert not visual.requested(text)
    assert visual.lookup_only("Покажи вкладку Modeling")
    assert not visual.lookup_only("Покажи кнопку Открыть и затем выбери файл")
    assert not visual.lookup_only("Как в Blender изменить материал?")
    assert parse('Нажми кнопку «Три».') == ("click_on", {"name":"Три", "exact":True})
    assert parse("Не нажми кнопку Три") is None
    assert parse("Нажми кнопку Три и закрой окно") is None


def test_visible_menu_not_remembered_coordinates():
    bar = [("file", 26, 44), ("edit", 48, 44), ("render", 77, 44)]
    assert visual._blender_menu(bar) == ("Edit", (48,44))
    assert visual._blender_menu([("edit", 52, 420)]) is None
    dropdown = [("undo", 67, 87), ("rename", 70, 235), ("preferences", 88, 335)]
    assert visual._blender_menu(dropdown) == ("Preferences", (88,335))
    assert visual._blender_menu(dropdown + [("preferences", 70, 351)]) is None
    assert not visual._blender_path("Покажи как открыть настройки и изменить язык")


def test_packaged_calc_host_is_not_a_browser_tab(monkeypatch):
    monkeypatch.setattr(win32, "list_windows", lambda: [(1, "Калькулятор"),(2, "Калькулятор")])
    monkeypatch.setattr(win32, "process_name", lambda h: "chrome.exe" if h == 1 else "applicationframehost.exe")
    monkeypatch.setattr(win32, "class_name", lambda h: "ApplicationFrameWindow")
    assert actions.find_running("calculator")[0] == 2


def test_mouse_cancel_before_down_and_fast_budget(monkeypatch):
    assert win32.click_duration(237) < .06 and win32.click_duration(5000) < .1
    sent = []
    valid = iter([True, False])
    monkeypatch.setattr(win32, "glide_to", lambda x,y: None)
    monkeypatch.setattr(win32, "_send", sent.append)
    token = win32.pointer_context.set((lambda: next(valid), True))
    try:
        with pytest.raises(win32.PointerCancelled):
            win32.click_at(1,1)
        assert not sent
    finally:
        win32.pointer_context.reset(token)


def test_late_playback_cannot_restore_previous_marker():
    async def run():
        drawn = []
        agent = Agent(lambda _: None, lambda _: None, draw=drawn.append)
        agent.mode = "guide"
        agent.task_running = True
        agent._snapshot = Snapshot("Test", [Element(1, "ButtonControl", "A", (1,1,7,7), None)])
        voice = LiveVoice(Settings("test"), NS(agent=agent))
        voice._wire = NS(counts={"played":0})
        await agent.call("highlight", {"element_id":1, "label":"Нажми A"})
        old = voice._hint_id
        assert not drawn
        assert agent.advance_guide()
        voice._show_hint(old)
        assert not drawn
        agent.reset_guide()
        await agent.call("highlight", {"element_id":1, "label":"Нажми B"})
        voice._show_hint(old)
        assert not drawn
        voice._show_hint(voice._hint_id)
        assert drawn[0][0].text == "Нажми B"
        voice._caption = "Нажми A"
        voice._guide_audio(b"\x10\x00" * 50)
        assert voice.player.pending_seconds == 0
    asyncio.run(run())
