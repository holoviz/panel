"""
Tests pn.config variables
"""
import builtins
import copy
import inspect
import sys
import threading

from concurrent.futures import ThreadPoolExecutor
from contextlib import nullcontext
from unittest.mock import patch

import pytest

from bokeh.core.has_props import _default_resolver
from bokeh.document import Document
from bokeh.settings import settings as bk_settings

from panel import config, state
from panel.config import panel_extension
from panel.io.state import set_curdoc
from panel.pane import HTML, panel
from panel.param import ParamFunction
from panel.reactive import ReactiveHTML, ReactiveHTMLMetaclass
from panel.tests.conftest import set_env_var
from panel.util import _descendents


def test_env_var_console_output():
    with set_env_var('PANEL_CONSOLE_OUTPUT', 'disable'):
        assert config.console_output == 'disable'
    with set_env_var('PANEL_CONSOLE_OUTPUT', 'replace'):
        assert config.console_output == 'replace'
    with config.set(console_output='disable'):
        with set_env_var('PANEL_DOC_BUILD', 'accumulate'):
            assert config.console_output == 'disable'


def test_config_set_console_output():
    with config.set(console_output=False):
        assert config.console_output == 'disable'
    with config.set(console_output='disable'):
        assert config.console_output == 'disable'
    with config.set(console_output='replace'):
        assert config.console_output == 'replace'
    with config.set(console_output='disable'):
        with config.set(console_output='accumulate'):
            assert config.console_output == 'accumulate'


@pytest.mark.usefixtures("with_curdoc")
def test_session_override():
    config.sizing_mode = 'stretch_width'
    assert config.sizing_mode == 'stretch_width'
    assert state.curdoc in config._session_config
    assert config._session_config[state.curdoc] == {'sizing_mode': 'stretch_width'}
    state.curdoc = None
    assert config.sizing_mode is None

@pytest.mark.usefixtures("with_curdoc")
def test_defer_load():
    try:
        defer_load_old = config.defer_load
        config.defer_load = True

        def test():
            return 1

        assert ParamFunction.applies(test)
        assert isinstance(panel(test), ParamFunction)
    finally:
        config.defer_load = defer_load_old

def test_console_output_replace_stdout(document, comm, get_display_handle):
    pane = HTML()
    with set_env_var('PANEL_CONSOLE_OUTPUT', 'replace'):
        model = pane.get_root(document, comm)
        handle = get_display_handle(model)

        pane._on_stdout(model.ref['id'], ['print output'])
        assert handle == {'text/html': 'print output</br>', 'raw': True}

        pane._on_stdout(model.ref['id'], ['new output'])
        assert handle == {'text/html': 'new output</br>', 'raw': True}

        pane._cleanup(model)
        assert model.ref['id'] not in state._handles


def test_console_output_accumulate_stdout(document, comm, get_display_handle):
    pane = HTML()
    model = pane.get_root(document, comm)
    handle = get_display_handle(model)

    pane._on_stdout(model.ref['id'], ['print output'])
    assert handle == {'text/html': 'print output</br>', 'raw': True}

    pane._on_stdout(model.ref['id'], ['new output'])
    assert handle == {'text/html': 'print output</br>\nnew output</br>', 'raw': True}

    pane._cleanup(model)
    assert model.ref['id'] not in state._handles


def test_console_output_disable_stdout(document, comm, get_display_handle):
    pane = HTML()
    with set_env_var('PANEL_CONSOLE_OUTPUT', 'disable'):
        model = pane.get_root(document, comm)
        handle = get_display_handle(model)

        pane._on_stdout(model.ref['id'], ['print output'])
        assert handle == {}

        pane._cleanup(model)
        assert model.ref['id'] not in state._handles


def test_console_output_replace_error(document, comm, get_display_handle):
    pane = HTML()
    with set_env_var('PANEL_CONSOLE_OUTPUT', 'replace'):
        model = pane.get_root(document, comm)
        handle = get_display_handle(model)

        try:
            1/0  # noqa: B018
        except Exception as e:
            pane._on_error(model.ref['id'], e)
        assert 'text/html' in handle
        assert 'ZeroDivisionError' in handle['text/html']

        try:
            1 + '2'  # noqa: B018
        except Exception as e:
            pane._on_error(model.ref['id'], e)
        assert 'text/html' in handle
        assert 'ZeroDivisionError' not in handle['text/html']
        assert 'TypeError' in handle['text/html']

        pane._cleanup(model)
        assert model.ref['id'] not in state._handles


def test_console_output_accumulate_error(document, comm, get_display_handle):
    pane = HTML()
    model = pane.get_root(document, comm)
    handle = get_display_handle(model)

    try:
        1/0  # noqa: B018
    except Exception as e:
        pane._on_error(model.ref['id'], e)
    assert 'text/html' in handle
    assert 'ZeroDivisionError' in handle['text/html']

    try:
        1 + '2' # noqa: B018
    except Exception as e:
        pane._on_error(model.ref['id'], e)
    assert 'text/html' in handle
    assert 'ZeroDivisionError' in handle['text/html']
    assert 'TypeError' in handle['text/html']

    pane._cleanup(model)
    assert model.ref['id'] not in state._handles


def test_console_output_disable_error(document, comm, get_display_handle):
    pane = HTML()
    with set_env_var('PANEL_CONSOLE_OUTPUT', 'disable'):
        model = pane.get_root(document, comm)
        handle = get_display_handle(model)

        try:
            1/0  # noqa: B018
        except Exception as e:
            pane._on_error(model.ref['id'], e)
        assert handle == {}

        pane._cleanup(model)
        assert model.ref['id'] not in state._handles


def test_env_var_npm_cdn():
    with set_env_var("PANEL_NPM_CDN", "https://cdn.jsdelivr.net/npm"):
        assert config.npm_cdn == "https://cdn.jsdelivr.net/npm"
    with set_env_var("PANEL_NPM_CDN", "https://unpkg.com"):
        assert config.npm_cdn == "https://unpkg.com"


def test_config_set_npm_cdn():
    with config.set(npm_cdn = "https://cdn.jsdelivr.net/npm"):
        assert config.npm_cdn == "https://cdn.jsdelivr.net/npm"
    with config.set(npm_cdn = "https://unpkg.com"):
        assert config.npm_cdn == "https://unpkg.com"


def test_config_set_restores_notifications_with_notification_messages():
    assert not config.notifications
    with config.set(ready_notification='Ready', disconnect_notification='Lost'):
        assert config.notifications
    assert not config.notifications


@pytest.mark.parametrize('query, theme', [
    (b'dark', 'dark'), (b'unknown', 'default'), (b'\xff', 'default')
])
def test_config_theme_from_query_arg(monkeypatch, query, theme):
    monkeypatch.setattr(type(state), 'session_args', property(lambda self: {'theme': [query]}))
    assert config.theme == theme


def test_validating_global_config_does_not_expose_value():
    events = []
    watcher = config.param.watch(lambda event: events.append(event.new), '_console_output')
    try:
        with config.set(console_output='disable'):
            assert config.console_output == 'disable'
            assert events == []
    finally:
        config.param.unwatch(watcher)


def test_session_config_first_access_from_concurrent_threads(monkeypatch):
    doc = Document()
    barrier = threading.Barrier(2)
    original = copy.copy
    css = config.raw_css
    copying = threading.local()

    def copy_css(value):
        if value is css and not getattr(copying, 'started', False):
            copying.started = True
            barrier.wait(timeout=5)
        return original(value)

    def access():
        with set_curdoc(doc):
            return config.raw_css

    monkeypatch.setattr(copy, 'copy', copy_css)
    with ThreadPoolExecutor(2) as pool:
        first, second = [pool.submit(access) for _ in range(2)]
    assert first.result() is second.result()
    assert first.result() is not css


@pytest.fixture
def extension(monkeypatch):
    monkeypatch.setattr(panel_extension, '_loaded', False)
    monkeypatch.setattr(panel_extension, '_loaded_extensions', [])
    # Keep the HoloViews backend setup out of these tests; they only cover
    # Panel's own extension bookkeeping.
    monkeypatch.delitem(sys.modules, 'holoviews', raising=False)
    with config.set(apply_signatures=False, load_entry_points=False, browser_info=False):
        yield panel_extension


@pytest.mark.parametrize('name', ['ace', 'codeeditor', 'codemirror', 'deckgl', 'echarts', 'filedropper', 'perspective', 'vizzu', 'vtk'])
def test_bundled_extension_is_noop(extension, caplog, name):
    extension(name)
    assert name not in extension._loaded_extensions
    assert name not in caplog.text


def test_extension_repeated_across_documents(extension, monkeypatch):
    applied = []
    monkeypatch.setattr(extension, '_apply_signatures', lambda self: applied.append(True))
    with patch('panel.config._descendents', wraps=_descendents) as scan:
        for _ in range(3):
            with set_curdoc(Document()):
                extension('notifications', 'tabulator', 'notifications', apply_signatures=True)
                extension('tabulator', 'notifications')
                assert state._extensions == ['notifications', 'tabulator']
        scan.assert_called_once_with(ReactiveHTML, concrete=True)
    assert extension._loaded_extensions == ['notifications', 'tabulator']
    assert applied == [True] * 6


def test_extension_notebook_repeats(extension, monkeypatch, caplog):
    monkeypatch.setattr(builtins, '__IPYTHON__', True, raising=False)
    monkeypatch.setattr(builtins, 'get_ipython', object, raising=False)
    monkeypatch.setattr(bk_settings.simple_ids, 'set_value', lambda value: None)
    extension('gridstack', 'floatpanel', 'gridstack')
    extension('tabulator', 'gridstack', 'unknown')
    extension('tabulator')
    assert extension._loaded_extensions == ['gridstack', 'floatpanel', 'tabulator']
    assert 'unknown extension not recognized' in caplog.text


def test_extension_restores_registration(extension, monkeypatch):
    from panel.models.tabulator import DataTabulator

    extension('tabulator', 'notifications')
    name = DataTabulator.__qualified_model__
    monkeypatch.delitem(_default_resolver._known_models, name)
    ReactiveHTMLMetaclass._loaded_extensions.clear()
    extension('tabulator', 'notifications')
    assert _default_resolver.known_models[name] is DataTabulator
    assert 'notifications' in ReactiveHTMLMetaclass._loaded_extensions
    assert extension._loaded_extensions == ['tabulator', 'notifications']


def test_extension_concurrent_model_registration(extension, monkeypatch):
    """Both sessions wait for the import and restore a missing model only once."""
    from panel.models import tabulator

    model = tabulator.DataTabulator
    name = model.__qualified_model__
    extension('tabulator')
    monkeypatch.delitem(_default_resolver._known_models, name)
    importing = threading.Barrier(2, timeout=5)

    def load(module):
        assert module == tabulator.__name__
        importing.wait()
        return tabulator

    def register():
        extension('tabulator')
        assert _default_resolver.known_models[name] is model

    with (
        patch('panel.config.import_module', load),
        patch.object(_default_resolver, 'add', wraps=_default_resolver.add) as add,
        ThreadPoolExecutor(max_workers=2) as pool,
    ):
        futures = [pool.submit(register) for _ in range(2)]
        for future in futures:
            future.result(timeout=10)
    add.assert_called_once_with(model)
    assert extension._loaded_extensions == ['tabulator']


@pytest.mark.parametrize('hook', ['_load_entry_points', '_apply_signatures'])
def test_extension_waits_for_setup(extension, monkeypatch, hook):
    """A session must not use partially registered classes or signatures."""
    started, release, second_started = threading.Event(), threading.Event(), threading.Event()
    calls = []

    def setup(self):
        calls.append(hook)
        if len(calls) == 1:
            started.set()
            assert release.wait(5)

    def second():
        second_started.set()
        extension()

    monkeypatch.setattr(extension, hook, setup)
    with config.set(load_entry_points=hook == '_load_entry_points', apply_signatures=hook == '_apply_signatures'):
        with ThreadPoolExecutor(max_workers=2) as pool:
            first = pool.submit(extension)
            try:
                assert started.wait(5)
                other = pool.submit(second)
                assert second_started.wait(5)
                with pytest.raises(TimeoutError):
                    other.result(timeout=0.1)
            finally:
                release.set()
            first.result(timeout=5)
            other.result(timeout=5)
    assert calls == ([hook] if hook == '_load_entry_points' else [hook, hook])


def test_extension_retries_failed_entry_points(extension, monkeypatch):
    calls = []

    def load(self):
        calls.append(True)
        if len(calls) == 1:
            raise RuntimeError('failed hook')
        extension()

    monkeypatch.setattr(extension, '_load_entry_points', load)
    with config.set(load_entry_points=True):
        with pytest.raises(RuntimeError, match='failed hook'):
            extension()
        extension()
    assert calls == [True, True]


def test_extension_enables_signatures_after_loading(extension, monkeypatch):
    applied = []
    monkeypatch.setattr(extension, '_apply_signatures', lambda self: applied.append(True))
    extension('tabulator', apply_signatures=False)
    assert not applied
    extension('tabulator', apply_signatures=True)
    assert applied == [True]
    extension()
    assert applied == [True, True]


def test_extension_applies_signatures_to_entry_points(extension, monkeypatch):
    classes = []

    def load_hook(self):
        class HookPane(HTML):
            def __init__(self, **params):
                super().__init__(**params)

        classes.append(HookPane)

    monkeypatch.setattr(extension, '_load_entry_points', load_hook)
    with patch('panel.config._descendents', return_value=classes):
        extension(apply_signatures=True, load_entry_points=True)
    assert 'width' in inspect.signature(classes[0].__init__).parameters


def test_extension_applies_signatures_to_classes_defined_between_calls(extension):
    # The sweep mutates constructors, so keep it local to this test.
    panes = []
    with patch('panel.config._descendents', return_value=panes):
        extension(apply_signatures=True)

        class LatePane(HTML):
            def __init__(self, **params):
                super().__init__(**params)

        panes.append(LatePane)
        extension(apply_signatures=True)
        signature = inspect.signature(LatePane.__init__)
        assert 'width' in signature.parameters
        assert signature.parameters['params'] == inspect.Parameter(
            'params', inspect.Parameter.VAR_KEYWORD, annotation='t.Any'
        )

        extension(apply_signatures=True)
        assert inspect.signature(LatePane.__init__) is signature


@pytest.mark.parametrize('in_session', [True, False])
def test_hidden_theme_watchers_see_new_value(in_session, monkeypatch):
    # Downstream libraries such as Lumen watch the hidden _theme parameter
    monkeypatch.setattr(config, '_theme_', None)
    events = []
    watcher = config.param.watch(
        lambda e: events.append((e.old, e.new, config.theme)), '_theme'
    )
    try:
        with set_curdoc(Document()) if in_session else nullcontext():
            config.theme = 'dark'
            config.theme = 'dark'
            config.theme = 'default'
    finally:
        config.param.unwatch(watcher)

    assert events == [('default', 'dark', 'dark'), ('dark', 'default', 'default')]


def test_hidden_theme_watchers_notified_when_config_set_exits(monkeypatch):
    monkeypatch.setattr(config, '_theme_', None)
    themes = []
    watcher = config.param.watch(lambda e: themes.append(config.theme), '_theme')
    try:
        with config.set(theme='dark'):
            pass
    finally:
        config.param.unwatch(watcher)

    assert themes == ['dark', 'default']
