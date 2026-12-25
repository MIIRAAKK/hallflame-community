import asyncio
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock, Mock

import pytest
from hallflame.agent import assistant, core, tools
from hallflame.executor import actions, win32
from hallflame.perception.uia import Snapshot, Element


def test_mouse_button_present_in_voice_and_planner_schemas():
    for declarations, names in [(tools.VOICE_DECLARATIONS, ('click_mark','click_on')),
                                (tools.PLANNER_DECLARATIONS, ('click','click_at'))]:
        for name in names:
            schema = next(x['parameters'] for x in declarations if x['name']==name)
            assert schema['properties']['button']['enum'] == ['left', 'right']
            assert 'button' not in schema['required']


def test_right_click_real_button_flags(monkeypatch):
    send = Mock()
    monkeypatch.setattr(win32, 'glide_to', Mock())
    monkeypatch.setattr(win32, '_mouse', lambda f: f)
    monkeypatch.setattr(win32, '_send', send)
    win32.click_at(12, 34, button='right')
    send.assert_called_once_with([win32.MOUSEEVENTF_RIGHTDOWN,win32.MOUSEEVENTF_RIGHTUP])


def test_right_click_dispatch_never_falls_back_to_left(monkeypatch):
    click, invoke = Mock(), Mock()
    monkeypatch.setattr(win32,'ensure_target_focused',lambda: 1)
    monkeypatch.setattr(win32,'click_at',click)
    monkeypatch.setattr(actions,'_on_screen',lambda x,y: True)
    monkeypatch.setattr(actions,'_invoke',invoke)
    snap = Snapshot('Test',[Element(1,'ButtonControl','Item',(10,20,30,40),None)],hwnd=1)
    result=core._dispatch('click',{'element_id':1,'button':'right'},snap,None)
    assert 'right-clicked' in result
    click.assert_called_once_with(20,30,button='right',double=False)
    click.reset_mock()
    monkeypatch.setattr(actions,'_on_screen',lambda x,y: False)
    assert actions.click(snap,1,button='right').startswith('error')
    invoke.assert_not_called();click.assert_not_called()
    assert actions.click(snap,1,button='middle').startswith('error')
    assert actions.click(snap,1,double=True,button='right').startswith('error')
    click.assert_not_called()


def test_coordinate_right_click_dispatch(monkeypatch):
    click = Mock()
    monkeypatch.setattr(win32,'ensure_target_focused',lambda: 1)
    monkeypatch.setattr(win32,'click_at',click)
    shot=NS(to_screen=lambda x,y:(30,40))
    result=core._dispatch('click_at',{'x':200,'y':300,'button':'right'},None,shot)
    assert 'right-clicked' in result
    click.assert_called_once_with(30,40,button='right',double=False)
    click.reset_mock()
    assert actions.click_at(shot,-1,50,button='right').startswith('error')
    click.assert_not_called()


def test_voice_mark_forwards_right_button():
    agent=NS(call=AsyncMock(return_value='right-clicked'))
    a=NS(agent=agent,user_words='right click this',_resolve_mark=AsyncMock(return_value=4),on_action=lambda:None,recorder=None)
    assert asyncio.run(assistant.Assistant._execute(a,'click_mark',{'mark':2,'button':'right'}))=='right-clicked'
    agent.call.assert_awaited_once_with('click',{'element_id':4,'double':False,'button':'right'})


def test_named_click_forwards_right_button():
    el=Element(4,'ButtonControl','Item',(0,0,10,10),None)
    snap=Snapshot('Test',[el],hwnd=1)
    a=NS(snapshot_time=core.time.monotonic(),last_action_end=0,_snapshot=snap)
    assert asyncio.run(core.Agent._resolve_named(a,'click_named',{'name':'Item','button':'right'})) == ('click',{'element_id':4,'double':False,'button':'right'})


def test_planner_reobserves_new_context_menu_before_next_action():
    from hallflame.agent.planner import Planner
    from hallflame.agent.backends import ToolCall, Turn
    from test_brain import FakeAgent, ScriptedBackend
    class Batch(ScriptedBackend):
        async def next_actions(self, history):
            self.seen.append(list(history))
            batch=self.script.pop(0)
            return Turn(role='model',tool_calls=[ToolCall(f'{len(self.seen)}-{i}',name,args) for i,(name,args) in enumerate(batch)])
    agent=FakeAgent(screens=['Window: File Explorer','Context menu: Properties'])
    backend=Batch([[('click',{'element_id':1,'button':'right'}),('click',{'element_id':99})],
                   [('done',{'summary':'context menu opened','success':True})]])
    assert asyncio.run(Planner(agent,backend).run('right click the file'))=='done: context menu opened'
    assert agent.calls == [('click',{'element_id':1,'button':'right'})]
    assert len(backend.seen)==2 and len(agent.observe_hints)==2
