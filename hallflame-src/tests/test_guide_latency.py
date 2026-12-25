"""Guide-only tools and passive marker responsiveness without desktop or network."""
import asyncio
from types import SimpleNamespace

from hallflame.agent.backends import OpenAIBackend, Turn
from hallflame.agent.core import Agent
from hallflame.agent.tools import GUIDE_PROMPT
from hallflame.perception.uia import Snapshot, Element


def test_guide_marker_ignores_mouse_pause_but_never_acts():
    async def run():
        drawn = []
        async def unexpected_approval(_):
            raise AssertionError('guide must not request approval to act')
        agent = Agent(unexpected_approval, lambda _: None, draw=drawn.append)
        try:
            agent.mode = 'guide'
            agent._snapshot = Snapshot('Test app', [Element(1,'ButtonControl','Save',(10,10,50,30),None)])
            agent.paused.set()
            result = await asyncio.wait_for(agent.call('highlight', {'element_id': 1, 'label': 'Click Save'}), .1)
            assert result.startswith('highlighted')
            assert drawn[-1][0].text == 'Click Save'
            assert (await asyncio.wait_for(agent.call('click', {'element_id': 1}), .1)).startswith('error: guide mode')
            agent.cancel.set()
            assert (await agent.call('clear_drawings', {})).startswith('cancelled')
        finally:
            agent._pool.shutdown(wait=True)
    asyncio.run(run())


def test_chatgpt_guide_only_sends_relevant_tools_and_keeps_actions_for_do_mode():
    async def run():
        b = OpenAIBackend('test-model', api_key='dummy')
        b.plan = True
        requests = []
        async def create(**kwargs):
            requests.append(kwargs)
            return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content='ok',tool_calls=[]))])
        sdk = b.client
        b.client = SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=create)))
        try:
            await b.next_actions([Turn(role='user',text=GUIDE_PROMPT+'TASK: show me where to click')])
            names = {t['function']['name'] for t in requests[-1]['tools']}
            assert names == {'highlight','point_at','clear_drawings','wait_for_user','done','ask_user'}
            assert 'Screen' in requests[-1]['messages'][0]['content']
            assert 'never' in requests[-1]['messages'][0]['content'].lower()
            await b.next_actions([Turn(role='user',text='TASK: open Notepad')])
            assert 'open_app' in {t['function']['name'] for t in requests[-1]['tools']}
            assert len(requests[-1]['tools']) > len(names)
        finally:
            await sdk.close()
    asyncio.run(run())