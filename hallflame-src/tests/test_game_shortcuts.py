import pytest
from hallflame.executor import catalog

@pytest.mark.parametrize('line,target',[
    ('URL=com.epicgames.launcher://apps/fn:abc:Fortnite?action=launch', 'com.epicgames.launcher://apps/fn:abc:Fortnite?action=launch'),
    ('URL=steam://run/123/', 'steam://rungameid/123'),
    ('URL=com.epicgames.launcher://apps/Fortnite?action=launch&silent=true', 'com.epicgames.launcher://apps/Fortnite?action=launch&silent=true'),
    ('URL=com.epicgames.launcher://apps/Fortnite?action=uninstall', None),
    ('URL=com.epicgames.launcher://apps/Fortnite?action=launch&url=https://example.com', None),
    ('URL=https://example.com', None),
    ('URL=file:///C:/Windows/System32/cmd.exe', None),
    ('URL=com.epicgames.launcher://apps/../Fortnite?action=launch', None),
    ('NOTURL=steam://run/123', None),
])
def test_game_shortcut_scheme_is_strict(line,target):
    assert catalog.game_shortcut(line) == target

def test_fortnite_pronunciation():
    app=catalog.App('Fortnite','com.epicgames.launcher://apps/Fortnite?action=launch')
    idx=catalog.Index([app])
    assert idx.lookup('\u0444\u043e\u0440\u0442\u043d\u0430\u0439\u0442').app == app
@pytest.mark.parametrize('encoding',['utf-8-sig','utf-16'])
def test_read_real_windows_shortcut_encoding(tmp_path,encoding):
    p=tmp_path/'Fortnite.url'
    p.write_text('[InternetShortcut]\nURL=com.epicgames.launcher://apps/fn:abc:Fortnite?action=launch\n',encoding=encoding)
    assert list(catalog.game_shortcut_targets(p)) == ['com.epicgames.launcher://apps/fn:abc:Fortnite?action=launch']