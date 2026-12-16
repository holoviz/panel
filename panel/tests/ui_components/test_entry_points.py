import importlib
import logging
import os
import subprocess
import sys
import types

from textwrap import dedent

import param
import pytest

import panel.entry_points

GROUPS = ('pane', 'widgets', 'layout')


class _EntryPoint:

    def __init__(self, name, value, package, loaded):
        self.name = name
        self.value = value
        self.dist = types.SimpleNamespace(name=package)
        self._loaded = loaded

    def load(self):
        self._loaded.append((self.name, self.value))
        module, _, attr = self.value.partition(':')
        return getattr(importlib.import_module(module), attr)


@pytest.fixture
def registry(panel_ui, monkeypatch):
    from panel.ui import _registry
    monkeypatch.setattr(_registry, '_entry_points', None)
    monkeypatch.setattr(_registry, '_components', {})
    monkeypatch.setattr(_registry, '_ambiguous_warned', set())
    monkeypatch.setattr(_registry, '_moved', {ns: {} for ns in GROUPS})
    return _registry


@pytest.fixture
def registered(registry, panel_ui, monkeypatch):
    loaded, lookups = [], []
    entry_points = {f'panel.ui.{ns}': [] for ns in GROUPS}

    def entry_points_by_group(groups):
        lookups.append(tuple(groups))
        return {group: list(entry_points[group]) for group in groups}

    def register(namespace, name, package, component=None, value=None):
        module = package.replace('-', '_')
        if module not in sys.modules:
            monkeypatch.setitem(sys.modules, module, types.ModuleType(module))
        if component is None:
            component = type(name, (), {})
        setattr(sys.modules[module], name, component)
        entry_points[f'panel.ui.{namespace}'].append(
            _EntryPoint(name, value or f'{module}:{name}', package, loaded)
        )
        return component

    monkeypatch.setattr(panel.entry_points, 'entry_points_by_group', entry_points_by_group)
    return types.SimpleNamespace(
        register=register, loaded=loaded, lookups=lookups, ui=panel_ui
    )


def _capture_debug(caplog):
    # param resets its logger to INFO when it creates it on first use.
    param.parameterized.get_logger()
    caplog.set_level(logging.DEBUG, logger='param')


def _messages(caplog, level=logging.WARNING):
    return [r.getMessage() for r in caplog.records if r.levelno == level]


@pytest.mark.parametrize('namespace', GROUPS)
def test_registered_component_resolves_in_its_namespace(registered, namespace):
    component = registered.register(namespace, 'MyComponent', 'panel-mine')
    assert getattr(registered.ui, namespace).MyComponent is component
    assert registered.loaded == [('MyComponent', 'panel_mine:MyComponent')]


@pytest.mark.parametrize('namespace', GROUPS)
def test_registered_component_resolves_flat(registered, namespace):
    component = registered.register(namespace, 'MyComponent', 'panel-mine')
    assert registered.ui.MyComponent is component


def test_registered_component_from_import(registered):
    component = registered.register('pane', 'MyPane', 'panel-mine')
    from panel.ui import MyPane as flat
    from panel.ui.pane import MyPane
    assert MyPane is flat is component


def test_registered_component_only_in_its_namespace(registered):
    registered.register('pane', 'MyPane', 'panel-mine')
    with pytest.raises(AttributeError, match="'panel.ui.widgets' has no attribute 'MyPane'"):
        registered.ui.widgets.MyPane  # noqa: B018


def test_registered_component_lookup_is_cached(registered):
    registered.register('pane', 'First', 'panel-first')
    registered.register('widgets', 'Second', 'panel-second')
    registered.ui.pane.First  # noqa: B018
    registered.ui.First  # noqa: B018
    registered.ui.Second  # noqa: B018
    registered.ui.widgets.Second  # noqa: B018
    assert not hasattr(registered.ui.layout, 'Third')
    assert registered.lookups == [('panel.ui.pane', 'panel.ui.widgets', 'panel.ui.layout')]
    assert registered.loaded == [('First', 'panel_first:First'), ('Second', 'panel_second:Second')]


def test_builtin_and_private_names_do_not_read_entry_points(registered):
    registered.ui.Button  # noqa: B018
    registered.ui.pane.Markdown  # noqa: B018
    assert not hasattr(registered.ui, '_repr_html_')
    assert not hasattr(registered.ui.pane, '__wrapped__')
    assert registered.lookups == []


def test_unknown_name_raises_attribute_error(registered):
    registered.register('pane', 'MyPane', 'panel-mine')
    with pytest.raises(AttributeError, match="'panel.ui' has no attribute 'DoesNotExist'"):
        registered.ui.DoesNotExist  # noqa: B018
    with pytest.raises(ImportError, match="cannot import name 'DoesNotExist'"):
        from panel.ui.pane import DoesNotExist  # noqa: F401
    assert registered.loaded == []


def test_registered_component_clashing_with_builtin_is_ignored(registered, caplog):
    _capture_debug(caplog)
    registered.register('pane', 'Markdown', 'panel-markdown')
    registered.register('pane', 'MyPane', 'panel-mine')
    registered.ui.pane.MyPane  # noqa: B018
    assert registered.ui.pane.Markdown.__module__ == 'panel.pane.markup'
    assert registered.loaded == [('MyPane', 'panel_mine:MyPane')]
    assert any(
        "Ignoring the 'Markdown' component registered in the 'panel.ui.pane' "
        "entry point group by panel-markdown" in m
        for m in _messages(caplog, logging.DEBUG)
    )
    assert _messages(caplog) == []


def test_registered_component_clashing_with_builtin_of_other_namespace_is_ignored(registered, caplog):
    # Otherwise panel.ui.pane.Button and panel.ui.Button would disagree.
    _capture_debug(caplog)
    registered.register('pane', 'Button', 'panel-button')
    with pytest.raises(AttributeError):
        registered.ui.pane.Button  # noqa: B018
    assert registered.ui.Button is registered.ui.widgets.Button
    assert 'Button' not in registered.ui._registry.names('pane')
    assert any("Ignoring the 'Button' component" in m for m in _messages(caplog, logging.DEBUG))


def test_registered_component_registered_twice_uses_first(registered, caplog):
    first = registered.register('pane', 'MyPane', 'panel-first')
    registered.register('pane', 'MyPane', 'panel-second')
    assert registered.ui.pane.MyPane is first
    assert any(
        "'MyPane' component is registered in the 'panel.ui.pane' entry point "
        "group by both panel-first and panel-second, using the former." in m
        for m in _messages(caplog)
    )


def test_name_registered_in_several_namespaces(registered, caplog):
    pane = registered.register('pane', 'Thing', 'panel-pane')
    widget = registered.register('widgets', 'Thing', 'panel-widget')
    assert registered.ui.pane.Thing is pane
    assert registered.ui.widgets.Thing is widget
    assert _messages(caplog) == []
    assert registered.ui.Thing is pane
    assert registered.ui.Thing is pane
    assert _messages(caplog) == [
        "The 'Thing' component is registered in panel.ui.pane by panel-pane and in "
        "panel.ui.widgets by panel-widget. panel.ui.Thing resolves to the former, "
        "import it from panel.ui.pane to be explicit."
    ]


def test_same_component_registered_in_several_namespaces(registered, caplog):
    component = registered.register('pane', 'Thing', 'panel-thing')
    registered.register('layout', 'Thing', 'panel-thing', component)
    assert registered.ui.Thing is registered.ui.layout.Thing is component
    assert _messages(caplog) == []


def test_registered_component_missing_attribute_raises_import_error(registered):
    registered.register('pane', 'MyPane', 'panel-mine', value='panel_mine:Missing')
    with pytest.raises(ImportError, match=(
        r"Could not import the 'MyPane' component that panel-mine registers in the "
        r"'panel.ui.pane' entry point group as 'panel_mine:Missing': AttributeError"
    )):
        from panel.ui.pane import MyPane  # noqa: F401
    with pytest.raises(ImportError, match="'MyPane' component that panel-mine"):
        hasattr(registered.ui, 'MyPane')


def test_registered_component_failing_import_raises_import_error(registered, monkeypatch):
    registered.register('widgets', 'MyWidget', 'panel-mine', value='panel_broken:MyWidget')
    monkeypatch.setitem(sys.modules, 'panel_broken', None)
    with pytest.raises(ImportError, match="'MyWidget' component that panel-mine") as excinfo:
        registered.ui.MyWidget  # noqa: B018
    assert isinstance(excinfo.value.__cause__, ImportError)


def test_dir_includes_registered_components(registered):
    registered.register('pane', 'MyPane', 'panel-mine')
    registered.register('widgets', 'MyWidget', 'panel-mine')
    assert 'MyPane' in dir(registered.ui.pane)
    assert 'MyWidget' not in dir(registered.ui.pane)
    assert {'MyPane', 'MyWidget', 'Button'} <= set(dir(registered.ui))
    assert 'Markdown' in dir(registered.ui.pane)
    assert registered.loaded == []


def test_registered_components_are_not_exported(registered):
    # `from panel.ui import *` would otherwise import every extension.
    registered.register('pane', 'MyPane', 'panel-mine')
    assert 'MyPane' not in registered.ui.__all__
    assert 'MyPane' not in registered.ui.pane.__all__
    namespace = {}
    exec('from panel.ui.pane import *', namespace)
    assert 'MyPane' not in namespace
    assert registered.loaded == []


def test_moved_component_without_package_raises(registered):
    registered.ui._registry._moved['pane']['Gone'] = 'panel-gone'
    with pytest.raises(ImportError, match=r'panel.ui.pane.Gone has moved .* `pip install panel-gone`'):
        from panel.ui.pane import Gone  # noqa: F401
    with pytest.raises(ImportError, match='pip install panel-gone'):
        registered.ui.Gone  # noqa: B018
    with pytest.raises(AttributeError):
        registered.ui.widgets.Gone  # noqa: B018


def test_moved_component_resolves_to_registered_package(registered):
    registered.ui._registry._moved['pane']['Gone'] = 'panel-gone'
    component = registered.register('pane', 'Gone', 'panel-gone')
    assert registered.ui.Gone is registered.ui.pane.Gone is component


def test_ui_entry_points_not_read_on_import(tmp_path):
    (tmp_path / 'fake_ext.py').write_text('class FakePane:\n    pass\n')
    dist = tmp_path / 'fake_ext-0.1.dist-info'
    dist.mkdir()
    (dist / 'METADATA').write_text('Metadata-Version: 2.1\nName: fake-ext\nVersion: 0.1\n')
    (dist / 'entry_points.txt').write_text('[panel.ui.pane]\nFakePane = fake_ext:FakePane\n')
    code = dedent("""
        import importlib.metadata as m
        import sys
        groups = []
        original = m.entry_points
        def entry_points(**kw):
            if kw.get('group', 'panel.ui').startswith('panel.ui'):
                groups.append(kw)
            return original(**kw)
        m.entry_points = entry_points
        import panel as pn
        import panel.ui
        from panel.ui import Button
        from panel.ui.pane import Markdown
        hasattr(panel.ui, '__wrapped__')
        print(groups, 'fake_ext' in sys.modules)
        from panel.ui.pane import FakePane
        from panel.ui import FakePane as flat
        print(FakePane is flat, FakePane.__module__, len(groups))
    """)
    env = dict(os.environ, PYTHONPATH=os.pathsep.join([str(tmp_path), *sys.path]))
    out = subprocess.run(
        [sys.executable, '-c', code], capture_output=True, text=True, check=True, env=env
    )
    assert out.stdout.splitlines() == ['[] False', 'True fake_ext 1']
