import param
import pytest

from panel.io.state import state
from panel.util.warnings import PanelDeprecationWarning


class Published(param.Parameterized):

    value = param.Integer(default=1)


def test_state_publish_is_deprecated():
    try:
        with pytest.warns(PanelDeprecationWarning, match="'pn.state.publish' is deprecated"):
            state.publish('deprecated', Published())
    finally:
        state._rest_endpoints.pop('deprecated', None)


class _EntryPoint:

    def __init__(self, name, loaded):
        self.name = name
        self._loaded = loaded

    def load(self):
        self._loaded.append(self.name)
        return lambda files, endpoint: [(self.name, files, endpoint)]


@pytest.fixture
def rest_entry_points(monkeypatch):
    import panel.io.rest as rest
    loaded = []
    monkeypatch.setattr(rest, 'entry_points_for', lambda group: iter(
        [_EntryPoint('first', loaded), _EntryPoint('second', loaded)] if group == 'panel.io.rest' else []
    ))
    monkeypatch.setattr(rest, 'REST_PROVIDERS', dict(rest.REST_PROVIDERS))
    return loaded


def test_rest_entry_points_are_not_loaded_on_import():
    import subprocess
    import sys
    code = (
        "import importlib.metadata as m, sys\n"
        "groups = []\n"
        "original = m.entry_points\n"
        "m.entry_points = lambda **kw: groups.append(kw.get('group')) or original(**kw)\n"
        "import panel.io.rest, panel.command.serve\n"
        "print('panel.io.rest' in groups)\n"
    )
    out = subprocess.run([sys.executable, '-c', code], capture_output=True, text=True, check=True)
    assert out.stdout.strip() == 'False'


def test_get_rest_provider_loads_only_the_requested_entry_point(rest_entry_points):
    from panel.io.rest import REST_PROVIDERS, get_rest_provider
    assert get_rest_provider('param') is REST_PROVIDERS['param']
    assert rest_entry_points == []
    assert get_rest_provider('second')(['app.py'], 'rest') == [('second', ['app.py'], 'rest')]
    assert rest_entry_points == ['second']


def test_get_rest_provider_unknown(rest_entry_points):
    from panel.io.rest import get_rest_provider
    with pytest.raises(ValueError, match="rest-provider 'missing' not recognized"):
        get_rest_provider('missing')
