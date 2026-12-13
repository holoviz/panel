import logging
import subprocess
import sys
import types

import param
import pytest

import panel.entry_points

from panel.config import config, panel_extension
from panel.io.state import state
from panel.reactive import ReactiveMetaBase


class _Dist:

    def __init__(self, name):
        self.name = name


class _EntryPoint:

    def __init__(self, name, value, package, loaded):
        self.name = name
        self.value = value
        self.dist = _Dist(package)
        self._loaded = loaded

    def load(self):
        self._loaded.append((self.name, self.value))
        return sys.modules[self.value]


@pytest.fixture
def extension_state(monkeypatch):
    # The first pn.extension call in a process also loads the eager
    # `panel.extension` group, which would show up in the recorded lookups.
    monkeypatch.setattr(config, 'load_entry_points', False)
    monkeypatch.setattr(panel_extension, '_entry_points', None)
    monkeypatch.setattr(panel_extension, '_loaded_extensions', [])
    monkeypatch.setattr(panel_extension, '_moved', {})


@pytest.fixture
def registered(monkeypatch, extension_state):
    loaded, lookups, entry_points = [], [], []

    def entry_points_for(group):
        lookups.append(group)
        return iter(entry_points if group == 'panel.extensions' else [])

    def register(name, package, module=None):
        module = module or package.replace('-', '_')
        monkeypatch.setitem(sys.modules, module, types.ModuleType(module))
        entry_points.append(_EntryPoint(name, module, package, loaded))

    monkeypatch.setattr(panel.entry_points, 'entry_points_for', entry_points_for)
    return types.SimpleNamespace(register=register, loaded=loaded, lookups=lookups)


def _capture_debug(caplog):
    # param resets its logger to INFO when it creates it on first use.
    param.parameterized.get_logger()
    caplog.set_level(logging.DEBUG, logger='param')


def _messages(caplog, level=logging.WARNING):
    return [r.getMessage() for r in caplog.records if r.levelno == level]


@pytest.mark.usefixtures('with_curdoc')
def test_registered_extension_is_loaded(registered):
    registered.register('myext', 'panel-myext')
    panel_extension('myext')
    assert registered.loaded == [('myext', 'panel_myext')]
    assert 'myext' in panel_extension._loaded_extensions
    assert 'myext' in state._extensions
    assert 'myext' in ReactiveMetaBase._loaded_extensions


def test_registered_extension_lookup_is_cached(registered):
    registered.register('first', 'panel-first')
    registered.register('second', 'panel-second')
    panel_extension('first')
    panel_extension('second')
    assert registered.lookups == ['panel.extensions']
    assert registered.loaded == [('first', 'panel_first'), ('second', 'panel_second')]


def test_builtin_extension_does_not_read_entry_points(registered):
    panel_extension('tabulator')
    assert registered.lookups == []


def test_registered_extension_clashing_with_builtin_is_ignored(registered, caplog):
    _capture_debug(caplog)
    registered.register('tabulator', 'panel-tabulator')
    registered.register('myext', 'panel-myext')
    panel_extension('tabulator', 'myext')
    assert registered.loaded == [('myext', 'panel_myext')]
    assert 'panel.models.tabulator' in sys.modules
    assert any(
        "Ignoring the 'tabulator' extension registered by panel-tabulator" in m
        for m in _messages(caplog, logging.DEBUG)
    )
    assert _messages(caplog) == []


def test_registered_extension_clashing_with_builtin_reactive_extension_is_ignored(registered, caplog):
    _capture_debug(caplog)
    registered.register('gridstack', 'panel-gridstack')
    registered.register('myext', 'panel-myext')
    panel_extension('myext')
    assert registered.loaded == [('myext', 'panel_myext')]
    assert any("Ignoring the 'gridstack' extension" in m for m in _messages(caplog, logging.DEBUG))


def test_registered_extension_registered_twice_uses_first(registered, caplog):
    registered.register('myext', 'panel-myext')
    registered.register('myext', 'other-myext')
    panel_extension('myext')
    assert registered.loaded == [('myext', 'panel_myext')]
    assert any(
        "'myext' extension is registered by both panel-myext and other-myext" in w
        for w in _messages(caplog)
    )


def test_moved_extension_imports_registered_package(registered, monkeypatch):
    monkeypatch.setitem(panel_extension._moved, 'myext', 'panel-myext')
    registered.register('myext', 'panel-myext')
    panel_extension('myext')
    assert registered.loaded == [('myext', 'panel_myext')]
    assert 'myext' in panel_extension._loaded_extensions


def test_moved_extension_without_package_raises(registered, monkeypatch):
    monkeypatch.setitem(panel_extension._moved, 'myext', 'panel-myext')
    with pytest.raises(ImportError, match=r'pip install panel-myext'):
        panel_extension('myext')
    assert 'myext' not in panel_extension._loaded_extensions


def test_unknown_extension_warns(registered, caplog):
    panel_extension('doesnotexist')
    assert registered.loaded == []
    assert 'doesnotexist extension not recognized and will be skipped.' in _messages(caplog)
    assert 'doesnotexist' not in panel_extension._loaded_extensions


def test_extension_entry_points_not_read_without_unknown_names():
    code = (
        "import importlib.metadata as m\n"
        "groups = []\n"
        "original = m.entry_points\n"
        "m.entry_points = lambda **kw: groups.append(kw.get('group')) or original(**kw)\n"
        "import panel as pn\n"
        "pn.extension('tabulator', 'gridstack')\n"
        "print('panel.extensions' in groups)\n"
    )
    out = subprocess.run([sys.executable, '-c', code], capture_output=True, text=True, check=True)
    assert out.stdout.strip() == 'False'
