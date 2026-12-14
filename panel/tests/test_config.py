"""
Tests pn.config variables
"""
import pytest

from panel import config, state
from panel.pane import HTML, panel
from panel.param import ParamFunction
from panel.tests.conftest import set_env_var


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


def test_extension_per_session_rerun_does_not_duplicate_state(monkeypatch):
    from bokeh.document import Document

    from panel.config import panel_extension
    from panel.io.state import set_curdoc

    monkeypatch.setattr(panel_extension, '_loaded_extensions', [])
    monkeypatch.setattr(panel_extension, '_loaded', True)
    applied = []
    monkeypatch.setattr(panel_extension, '_apply_signatures', lambda: applied.append(1))

    docs = [Document() for _ in range(3)]
    for doc in docs:
        with set_curdoc(doc):
            panel_extension('tabulator', 'codeeditor')

    assert panel_extension._loaded_extensions == ['tabulator', 'codeeditor']
    for doc in docs:
        assert state._extensions_[doc] == ['tabulator', 'codeeditor']
    assert applied == []


def test_extension_twice_in_one_session_does_not_duplicate_state(monkeypatch):
    from bokeh.document import Document

    from panel.config import panel_extension
    from panel.io.state import set_curdoc

    monkeypatch.setattr(panel_extension, '_loaded_extensions', [])
    monkeypatch.setattr(panel_extension, '_loaded', True)

    doc = Document()
    with set_curdoc(doc):
        panel_extension('tabulator', 'codeeditor')
        panel_extension('tabulator', 'codeeditor')

    assert panel_extension._loaded_extensions == ['tabulator', 'codeeditor']
    assert state._extensions_[doc] == ['tabulator', 'codeeditor']
