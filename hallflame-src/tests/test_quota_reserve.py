import asyncio
from types import SimpleNamespace
import pytest
from hallflame.agent.backends import QuotaReserveBackend, PlanError, PlanLimitError, Turn, ToolCall

class Provider:
    def __init__(self, name, response):
        self.name, self.response, self.client, self.history = name, response, None, []
    async def next_actions(self, history):
        self.history.append(list(history))
        if isinstance(self.response, BaseException):
            raise self.response
        return self.response

def test_quota_only_switch_and_current_progress():
    a=Provider("chatgpt:astra",PlanLimitError("quota"))
    b=Provider("gemini:flash",Turn("model",tool_calls=[ToolCall("new","done",{"success":True})]))
    chain=QuotaReserveBackend(a,b)
    hist=[Turn("user",text="old"),Turn("model",raw={"old":"call"}),Turn("user",text="Progress: click succeeded",image=b"new",tool_results=[(ToolCall("old","click",{}),"done")])]
    assert asyncio.run(chain.next_actions(hist)).tool_calls[0].name=="done"
    assert chain.plan and chain.name=="gemini:flash"
    assert len(b.history[0])==1 and b.history[0][0].text=="Progress: click succeeded"
    assert not b.history[0][0].tool_results and b.history[0][0].image==b"new"
    asyncio.run(chain.next_actions(hist))
    assert len(a.history)==1
    chain._until=0
    a.response=Turn("model",raw={"new":"reply"})
    assert asyncio.run(chain.next_actions([Turn("user",text="new task")])) is a.response
    assert chain.name=="chatgpt:astra"

def test_no_fallback_for_nonquota_or_cancellation():
    for error in (PlanError("denied"),PlanError("invalid action"),asyncio.CancelledError()):
        a=Provider("chatgpt:astra",error)
        b=Provider("gemini:flash",Turn("model"))
        with pytest.raises(type(error)):
            asyncio.run(QuotaReserveBackend(a,b).next_actions([Turn("user",text="task")]))
        assert not b.history
