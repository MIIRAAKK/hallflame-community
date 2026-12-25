from types import SimpleNamespace
from hallflame.agent.tools import system_prompt
from hallflame.config import Settings
from hallflame.voice.live import LiveVoice


def test_beta_voice_style_is_scoped_to_spoken_output(monkeypatch):
    v = SimpleNamespace(settings=Settings('stub', voice='Puck'), non_blocking=False, _resume_handle=None)
    monkeypatch.delenv('HALLFLAME_CHATGPT_BETA', raising=False)
    original = LiveVoice._config(v)
    assert original.system_instruction == system_prompt(v.settings.talk)
    monkeypatch.setenv('HALLFLAME_CHATGPT_BETA', '1')
    beta = LiveVoice._config(v)
    assert beta.system_instruction.startswith(original.system_instruction)
    assert 'natural standard Russian (ru-RU)' in beta.system_instruction
    assert 'Latin American Spanish accent' not in beta.system_instruction
    assert 'Russian' in beta.system_instruction
    assert beta.speech_config.voice_config.prebuilt_voice_config.voice_name == 'Puck'
    assert beta.tools == original.tools
