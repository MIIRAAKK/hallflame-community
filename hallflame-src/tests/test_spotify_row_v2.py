import sys,time
from types import SimpleNamespace as NS
from hallflame.executor import spotify as sp

class Control:
    def __init__(self, kind, name='', children=(),enabled=True):
        self.ControlTypeName=kind;self.Name=name;self.children=list(children);self.IsEnabled=enabled
    def GetChildren(self): return self.children

def walk(c,maxDepth=24,depth=0):
    yield c,depth
    if depth<maxDepth:
        for child in c.children: yield from walk(child,maxDepth,depth+1)

def row(title='Test Title',artist='Test Artist',visible_artist='Test Artist',visible_title='Test Title'):
    play=Control('ButtonControl',f'\u0412\u043a\u043b\u044e\u0447\u0438\u0442\u044c \u0442\u0440\u0435\u043a \u00ab{title}\u00bb \u0438\u0441\u043f\u043e\u043b\u043d\u0438\u0442\u0435\u043b\u044f {artist}')
    meta=Control('DataItemControl','metadata',[Control('TextControl',visible_title),Control('HyperlinkControl',visible_artist)])
    return Control('DataItemControl','unstructured combined row label',[Control('DataItemControl','play cell',[play]),meta]),play

def test_new_spotify_row_authenticates_title_artist_and_play(monkeypatch):
    good,button=row()
    root=Control('WindowControl','Spotify',[Control('DataGridControl','',[good])])
    monkeypatch.setitem(sys.modules,'uiautomation',NS(WalkControl=walk,ControlFromHandle=lambda _:root))
    found=sp._row(good)
    assert found and (found.title,found.artist)==('Test Title','Test Artist') and found.button is button
    assert sp._row(row(visible_artist='Wrong Artist')[0]) is None
    assert sp._row(row(visible_title='Different Title')[0]) is None
    assert sp._rows(5,lambda:False,time.monotonic()+1,'Test Title','Test Artist')==[found]

def test_remaster_is_fallback_but_not_remix():
    normal=sp.Track('Test Title','Test Artist')
    remaster=sp.Track('Test Title - 2011 Remaster','Test Artist')
    remix=sp.Track('Test Title - Live Remix','Test Artist')
    assert sp.choose('Test Title','Test Artist',[remaster])[0]==remaster
    assert sp.choose('Test Title','Test Artist',[remaster,normal])[0]==normal
    assert sp.choose('Test Title','Test Artist',[remix])[0] is None
    assert sp.choose('Test Title - Live Remix','Test Artist',[normal])[0] is None

def test_original_play_and_search_intent_overrides_model_confusion(tmp_path):
    import asyncio
    from hallflame.agent.assistant import Assistant
    from hallflame.agent.planner import Planner
    from hallflame.agent.workflows import Store
    from test_brain import FakeAgent, ScriptedBackend
    async def run():
        agent=FakeAgent(); assistant=Assistant(agent,Planner(agent,ScriptedBackend([])),Store(tmp_path))
        async def reply(_): pass
        assistant.user_words='play Test Title by Test Artist on Spotify'
        await assistant.handle('spotify',{'action':'search','title':'Test Title','artist':'Test Artist'},reply)
        assert agent.calls[-1]==('spotify',{'action':'play','title':'Test Title','artist':'Test Artist'})
        assistant.user_words='find Test Title by Test Artist on Spotify'
        await assistant.handle('spotify',{'action':'play','title':'Test Title','artist':'Test Artist'},reply)
        assert agent.calls[-1]==('spotify',{'action':'search','title':'Test Title','artist':'Test Artist'})
    asyncio.run(run())