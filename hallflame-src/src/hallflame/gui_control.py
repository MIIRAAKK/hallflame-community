"""Private parent-pipe controls used only by the authenticated GUI launcher."""
import json


def dispatch(line, *, on_text, on_mute, on_stop):
    if len(line) > 16000:
        return False
    try:
        data = json.loads(line)
    except (ValueError, TypeError):
        return False
    if not isinstance(data, dict):
        return False
    name = data.get('command')
    if name == 'text' and set(data) == {'command','text'}:
        value = data['text']
        if isinstance(value, str) and 0 < len(value) <= 2000 and value.strip():
            on_text(value)
            return True
    if name == 'mute' and set(data) == {'command','muted'} and type(data['muted']) is bool:
        on_mute(data['muted'])
        return True
    if name == 'stop_task' and set(data) == {'command'}:
        on_stop()
        return True
    return False