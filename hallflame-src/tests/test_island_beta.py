"""No user windows, microphone, external services, account or playback."""
import asyncio
import json
import time
from contextlib import asynccontextmanager
from types import SimpleNamespace as NS

import pytest

from hallflame.agent.assistant import Assistant
from hallflame.agent.planner import Planner
from hallflame.agent.shortcuts import parse
from hallflame.agent.workflows import Store
from hallflame.config import Settings
from hallflame.executor import catalog as cat, spotify as music, actions
from hallflame.voice import live
from hallflame.voice.island import IslandLink, proof
from hallflame.voice.screenfeed import ScreenFeed
from test_brain import FakeAgent, ScriptedBackend

@pytest.fixture
def installed(monkeypatch):
    apps=["Firefox","Firefox Developer Edition","Steam","SteamVR","Unity","Unity Hub","Blender",
          "Spotify","Counter-Strike 2","Notepad","Grand Theft Auto V Legacy",
          "Assassin's Creed Unity","Dota 2","Audio Lab 11","Audio Lab 12","Photoshop",
          "PowerShell","Uninstall Firefox","Script"]
    idx=cat.Index(cat.App(n,n+".exe","pwsh.exe" if n=="Script" else "") for n in apps)
    monkeypatch.setattr(cat,"_index",idx)
    monkeypatch.setattr(cat,"_last_refresh",time.monotonic())
    return idx

@pytest.mark.parametrize("query,expected",[
    ("юнити","Unity"),("ЮНИТИ ХАБ","Unity Hub"),("ассасинс крид юнити","Assassin's Creed Unity"),
    ("стим","Steam"),("SteamVR","SteamVR"),("blnder","Blender"),("файерфокс","Firefox"),
    ("Firefox Developer Edition","Firefox Developer Edition"),("firefoxs","Firefox"),
    ("спатифай","Spotify"),("Споти фай","Spotify"),("ифщ",""),("кс два","Counter-Strike 2"),
    ("кс 3",""),("дота 2","Dota 2"),("Audio Lab 10",""),("script",""),("powerShell",""),
    ("uninstall firefox",""),("steam tools",""),("блокнот","Notepad"),("ыенуфь",""),
    ("ыеуфь","Steam"),("гта 5","Grand Theft Auto V Legacy")])
def test_app_names(installed,query,expected):
    found=cat.resolve(query)
    assert (found.app.name if found.app else "")==expected

def test_close_match_must_ask_and_not_guess():
    idx=cat.Index([cat.App("Studio 2024","a.exe"),cat.App("Studio 2025","b.exe")])
    result=idx.lookup("studio")
    assert result.app is None and len(result.alternatives)==2

def test_process_must_own_window(monkeypatch,installed):
    w=actions.win32
    monkeypatch.setattr(w,"list_windows",lambda:[(4,"Spotify – Firefox"),(5,"Other")])
    monkeypatch.setattr(w,"process_name",lambda h:"firefox.exe" if h==4 else "spotify.exe")
    assert actions.find_running("spotify")[0]==5
    assert actions.find_running("steam") is None
    assert actions.open_app("steam",cancelled=lambda:True).startswith("cancelled")

def test_simple_and_complex_are_distinct(installed):
    for text in ("открой спотифай","открой Юнити хаб","запусти игру кс 2","open Firefox"):
        assert parse(text)[0]=="open_app"
    for text in ("не открывай Steam","запусти Unity и создай проект","открой Firefox и зайди на сайт",
                 "Открой Blender, затем покажи куб","открой калькулятор и напиши","открой powershell","выполни команды",
                 "как открыть стим","в Spotify не нажимай паузу"):
        assert parse(text) is None
    assert parse("Найди Кукушка от Кино в Спотифай")[1]==dict(action="search",title="Кукушка",artist="Кино")
    assert parse("play One More Time by Daft Punk on Spotify")[1]==dict(action="play",title="One More Time",artist="Daft Punk")
    assert parse("Spotify, пауза")[1]=={"action":"pause"}
    assert parse("включи в Spotify трек One More Time от Daft Punk")[1]["title"]=="One More Time"

def test_music_resolution():
    hit=music.Track("One More Time","Daft Punk")
    alt=music.Track("One More Time","Other")
    remix=music.Track("One More Time - Radio Edit","Daft Punk")
    assert music.choose("One More Time","Daft Punk",[alt,remix,hit])[0]==hit
    assert music.choose("one more time","",[alt,hit])[1].startswith("question")
    assert music.choose("one more time","Daft Punk",[alt,remix])[0] is None
    assert music.choose("One More Time Daft Punk","",[hit])[0]==hit
    assert music.choose("Кукушка","Кино",[music.Track("Кукушка","Кино")])[0]
    assert music.choose("Kukushka","Kino",[music.Track("Кукушка","Кино")])[0]
    assert music.choose("Verano","Garcia",[music.Track("Verano","García")])[0]
    assert music.choose("Зима 2","Кино",[music.Track("Зима 3","Кино")])[0] is None
    assert music.choose("one more","Daft Punk",[hit])[0] is None
    assert music.choose("Уан Мор Тайм","Дафт Панк",[hit])[0]==hit
    assert music.choose("Shape of You","Эд Ширан",[music.Track("Shape of You","Эд Ширан")])[0]
    assert music.choose("Лав Стори","Тейлор Свифт",[music.Track("Love Story","Taylor Swift")])[0]

def test_play_verified_once_and_never_toggled(monkeypatch):
    monkeypatch.setattr(music.time,"sleep",lambda s:None)
    events=[]
    track=music.Track("Song","Artist")
    class Session:
        async def current(self):
            return music.Track("Song","Artist",playing=bool(events))
    def lookup(t,a,c):return (1,track),""
    def invoke(*args):events.append("explicit play");return True
    for _ in range(25):
        result=music.execute("play","Song","Artist",media=Session(),lookup=lookup,invoke=invoke)
        assert result.startswith("done:")
    assert events==["explicit play"]
    assert music.execute("search","Song","Artist",media=Session(),lookup=lookup,invoke=invoke).startswith("done:")
    assert events==["explicit play"]
    assert music.execute("play","Song",cancelled=lambda:True)=="cancelled"

def test_unverified_and_failed_player_never_retry(monkeypatch):
    monkeypatch.setattr(music.time,"sleep",lambda s:None)
    events=[]
    class Session:
        async def current(self):return music.Track("Not it","Other",playing=True)
    def lookup(t,a,c):return (1,music.Track(t,a)),""
    def invoke(*args):events.append(1);return True
    assert music.execute("play","Song","Artist",media=Session(),lookup=lookup,invoke=invoke).startswith("warning")
    assert events==[1]
    assert not music.PLAY.match("Пауза")
    assert not music.PLAY.match("Pause Artist")
    assert not music.PLAY.match("Playlists")

def test_instant_and_typed_bypass_models(tmp_path,installed):
    async def go():
        agent=FakeAgent()
        backend=ScriptedBackend([])
        assistant=Assistant(agent,Planner(agent,backend),Store(tmp_path))
        v=live.LiveVoice(Settings("fake",screen_feed=False),assistant)
        v._loop=asyncio.get_running_loop()
        v._local_worker=asyncio.create_task(v._direct_text())
        for n in range(50):
            v.send_text("Открой Юнити Хаб")
            async with asyncio.timeout(1):
                while len(agent.calls)<=n:await asyncio.sleep(.001)
        assistant.user_words="Открой Firefox"
        replies=[]
        async def reply(s):replies.append(s)
        await assistant.handle("do_task",{"task":"open Firefox"},reply)
        assert len(agent.calls)==51 and not backend.seen and len(replies)==1
        assert all(n=="open_app" for n,a in agent.calls)
        v._local_worker.cancel()
        await asyncio.gather(v._local_worker,return_exceptions=True)
        assert not assistant.busy and not agent.task_running
    asyncio.run(go())

def test_oscillating_click_wait_stops():
    agent=FakeAgent(screens=[f"window {i} moving" for i in range(10)])
    script=[("click_at",dict(x=100+i,y=200)) if i%2==0 else ("wait",dict(seconds=.1)) for i in range(10)]
    result=asyncio.run(Planner(agent,ScriptedBackend(script)).run("select once"))
    assert result.startswith("failed: repeated click") and len(agent.calls)==4
    assert not agent.task_running

def test_session_1006_followed_by_1007_recovers_and_auth_stops(monkeypatch):
    async def go():
        v=live.LiveVoice(Settings("fake",screen_feed=False),NS(agent=FakeAgent(),busy=False))
        events=[]
        class E(Exception):
            def __init__(self,code,msg=""):super().__init__(msg);self.code=code
        @asynccontextmanager
        async def connect(**kw):
            events.append(kw["config"].session_resumption.handle)
            if len(events)==2:raise E(1007,"quota")
            if len(events)==3:raise E(1011)
            if len(events)==5:raise E(1007,"API key not valid")
            yield NS(setup_complete=True)
        async def session(*args):
            if len(events)==1:
                v._resume_handle="clean"
                v._clean_turn=True
            raise E(1006)
        async def skip(t):pass
        monkeypatch.setattr(live.asyncio,"sleep",skip)
        v._run_session=session
        await v.serve(NS(aio=NS(live=NS(connect=connect))))
        assert events==[None,"clean",None,None,None]
    asyncio.run(go())

def test_no_idle_frames_when_muted_or_idle(monkeypatch):
    async def go():
        from hallflame.voice import screenfeed
        monkeypatch.setattr(screenfeed,"INTERVAL",.01)
        calls=[]
        async def peek():calls.append(1);return None,None
        f=ScreenFeed(NS(peek=peek,task_running=False))
        job=asyncio.create_task(f.run(None))
        await asyncio.sleep(.05)
        assert not calls
        f.wake(.2)
        await asyncio.sleep(.06)
        assert 1<=len(calls)<=8
        f.suspend()
        n=len(calls)
        await asyncio.sleep(.05)
        assert len(calls)==n
        job.cancel()
        await asyncio.gather(job,return_exceptions=True)
    asyncio.run(go())

def test_island_proof_telemetry_controls_and_isolation():
    from websockets.asyncio.client import connect
    from websockets.exceptions import ConnectionClosed,InvalidStatus
    async def go():
        key=bytes(range(32))
        events=[]
        link=IslandLink(events.append,lambda:events.append("stop"),key=key)
        assert await link.start(0)
        url="ws://127.0.0.1:"+str(link._server.sockets[0].getsockname()[1])+"/voice"
        async def open_ui():return await connect(url,origin="http://tauri.localhost",proxy=None)
        try:
            with pytest.raises(InvalidStatus):
                await connect(url,origin="https://example.org",proxy=None)
            async with await open_ui() as client:
                await client.recv()
                await client.send("unmute")
                with pytest.raises(ConnectionClosed):await client.recv()
            assert not events
            async with await open_ui() as client:
                greeting=json.loads(await client.recv())
                assert greeting["proof"]==proof(key,"island-server",greeting["challenge"])
                await client.send(proof(key,"island-ui",greeting["challenge"]))
                await client.recv()
                for state in ("listening","thinking","speaking","executing"):
                    link.publish(state,False)
                    assert json.loads(await client.recv())=={"phase":state,"muted":False}
                for cmd in ("mute","unmute","stop","open_app"):await client.send(cmd)
                with pytest.raises(ConnectionClosed):await client.recv()
                assert events==[True,False,"stop"]
        finally:await link.close()
    asyncio.run(go())
