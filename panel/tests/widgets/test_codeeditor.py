import threading

from unittest.mock import patch

import pytest

from panel import config, state
from panel.custom import JSComponent
from panel.models.esm import DataEvent
from panel.widgets import CodeEditor


def test_editor_imports_are_lazy():
    import subprocess
    import sys

    subprocess.run([sys.executable, '-c', """
import inspect
import sys
import panel as pn

assert 'CodeEditor' in dir(pn.widgets)
assert 'panel._extensions.codemirror' not in sys.modules
pn.extension(apply_signatures=True)
for cls in (pn.widgets.CodeEditor, pn.widgets.CodeMirror, pn.widgets.CodeMirrorDiff):
    params = inspect.signature(cls.__init__).parameters
    assert params['language'].kind == inspect.Parameter.KEYWORD_ONLY
    assert ('original' in params) == (cls is pn.widgets.CodeMirrorDiff)
assert pn.widgets.CodeEditor is pn.widgets.codeeditor.CodeEditor
assert pn.ui.CodeMirror is pn.widgets.CodeMirror
assert pn.ui.CodeMirrorDiff is pn.widgets.CodeMirrorDiff
"""], check=True)


def test_ace_compatibility(document):
    import panel as pn

    from panel.models.ace import AcePlot, ace_themes
    from panel.widgets.codeeditor import CodeEditor as Editor

    assert Editor is pn.widgets.CodeEditor
    assert Editor.param.theme.objects == list(ace_themes)
    assert isinstance(Editor().get_root(document), AcePlot)


def test_ace(document, comm):
    editor = CodeEditor(value="Hello, World", language="python")
    widget = editor.get_root(document, comm=comm)

    assert isinstance(widget, JSComponent._bokeh_model)
    assert editor.value == "Hello, World"
    assert editor.language == "python"

    # Try changes
    editor._process_events({"value": "Hi there!"})
    assert editor.value == "Hi there!"


def test_ace_keyboard_accessible_and_soft_wrap(document, comm):
    editor = CodeEditor(value="x", keyboard_accessible=True, soft_wrap=True)
    model = editor.get_root(document, comm=comm)
    assert model.data.keyboard_accessible and model.data.soft_wrap

    editor.param.update(keyboard_accessible=False, soft_wrap=False)
    assert not model.data.keyboard_accessible and not model.data.soft_wrap


def test_ace_input(document, comm):
    editor = CodeEditor(value="", language="python")
    editor.value = "Hello World!"
    assert editor.value == "Hello World!"
    assert editor.value_input == "Hello World!"

    editor.value = ""
    assert editor.value == ""
    assert editor.value_input == ""

def test_code_editor_theme():
    assert CodeEditor(value="My theme is appropriate").theme == CodeEditor.param.theme.default
    assert CodeEditor(value="My theme is appropriate", theme="dracula").theme == "dracula"

    with patch('panel.config._config.theme', new_callable=lambda: "default"):
        assert CodeEditor(value="My theme is appropriate").theme == CodeEditor.param.theme.default

    with patch('panel.config._config.theme', new_callable=lambda: "dark"):
        assert CodeEditor(value="My theme is appropriate").theme == CodeEditor.THEME_CONFIGURATION[config.theme]

    with patch('panel.config._config.theme', new_callable=lambda: "dark"):
        assert CodeEditor(value="My theme is appropriate", theme="chrome").theme == "chrome"


def test_ace_markers(document, comm):
    markers = [{"start_row": 0, "end_row": 1, "gutter_class": "changed"}]
    editor = CodeEditor(value="a\nb\nc", markers=markers)
    model = editor.get_root(document, comm=comm)
    assert model.data.markers == markers

    editor.markers = [{"start_row": 2, "class": "only"}]
    assert model.data.markers == [{"start_row": 2, "class": "only"}]

    editor.markers = []
    assert model.data.markers == []


@pytest.mark.parametrize("marker", [
    {"end_row": 1},
    {"start_row": "1"},
    {"start_row": -1},
    {"start_row": True},
    {"start_row": 0, "end_row": False},
    {"start_row": 2, "end_row": 1},
    {"start_row": 0, "type": "block"},
])
def test_ace_markers_invalid(marker):
    with pytest.raises(ValueError):
        CodeEditor(markers=[marker])


def test_ace_markers_invalid_not_stored():
    markers = [{"start_row": 1}]
    editor = CodeEditor(markers=markers)
    with pytest.raises(ValueError):
        editor.markers = [{"start_row": -1}]
    assert editor.markers == markers


def _code_theme_sheets(model):
    return [sheet for sheet in model.stylesheets if isinstance(sheet, str) and '--code-' in sheet]


def test_code_editor_without_code_theme(document, comm):
    editor = CodeEditor(value="x = 1")
    model = editor.get_root(document, comm=comm)
    assert model.data.theme == "github_light_default"
    assert not _code_theme_sheets(model)


def test_code_editor_code_theme(document, comm):
    pytest.importorskip('pygments')
    editor = CodeEditor(value="x = 1", theme="monokai", code_theme="github")
    model = editor.get_root(document, comm=comm)
    assert model.data.theme == "panel"
    sheets = _code_theme_sheets(model)
    assert len(sheets) == 1 and '--code-keyword: light-dark(#cf222e, ' in sheets[0]

    editor.theme = "dracula"
    assert model.data.theme == "panel"

    editor.code_theme = ("friendly", "monokai")
    sheets = _code_theme_sheets(model)
    assert len(sheets) == 1 and 'light-dark(#f0f0f0, #272822)' in sheets[0]

    editor.code_theme = None
    assert model.data.theme == "dracula"
    assert not _code_theme_sheets(model)


def test_code_editor_code_theme_set_after_render(document, comm):
    pytest.importorskip('pygments')
    editor = CodeEditor(value="x = 1", stylesheets=[':host { --custom: 1; }'])
    model = editor.get_root(document, comm=comm)

    editor.code_theme = "solarized"
    assert model.data.theme == "panel"
    assert ':host { --custom: 1; }' in model.stylesheets
    sheets = _code_theme_sheets(model)
    assert len(sheets) == 1 and '--code-block-bg: light-dark(#fdf6e3, #002b36);' in sheets[0]

    editor.stylesheets = [':host { --custom: 2; }']
    assert ':host { --custom: 2; }' in model.stylesheets
    assert len(_code_theme_sheets(model)) == 1


def test_code_editor_code_theme_default(document, comm):
    editor = CodeEditor(value="x = 1", code_theme="default")
    model = editor.get_root(document, comm=comm)
    assert model.data.theme == "panel"
    assert model.stylesheets == CodeEditor(value="x = 1").get_root(document, comm=comm).stylesheets


@pytest.mark.parametrize('theme', ['not-a-style', ('monokai',), ('monokai', 'not-a-style'), 1])
def test_code_editor_code_theme_invalid_keeps_value(document, comm, theme):
    pytest.importorskip('pygments')
    editor = CodeEditor(value="x = 1", code_theme="monokai")
    model = editor.get_root(document, comm=comm)
    with pytest.raises(ValueError):
        editor.code_theme = theme
    assert editor.code_theme == "monokai"
    assert model.data.theme == "panel"
    sheets = _code_theme_sheets(model)
    assert len(sheets) == 1 and '#272822' in sheets[0]


def test_code_editor_code_theme_unknown():
    pytest.importorskip('pygments')
    with pytest.raises(ValueError, match="Unknown code theme 'not-a-style'"):
        CodeEditor(code_theme='not-a-style')


def test_code_editor_cursor(document, comm):
    editor = CodeEditor(value='a\nbc', cursor=(0, 1))
    model = editor.get_root(document, comm=comm)
    assert model.data.cursor == (0, 1)
    model.data.cursor = (1, 2)
    assert editor.cursor == (1, 2)
    editor.goto(1)
    assert editor.cursor == model.data.cursor == (1, 0)


@pytest.mark.parametrize('position', [(-1, 0), (0, -1), (False, 1), (0, 0.5), (1,), 'ab'])
def test_code_editor_invalid_position(position):
    editor = CodeEditor()
    with pytest.raises(ValueError):
        editor.cursor = position
    assert editor.cursor == (0, 0)
    with pytest.raises(ValueError):
        editor.replace('a', start=position, end=(0, 1))


@pytest.mark.parametrize(('start', 'end'), [((0, 1), None), (None, (0, 1)), ((1, 0), (0, 1))])
def test_code_editor_invalid_range(start, end):
    with pytest.raises(ValueError):
        CodeEditor().replace('a', start=start, end=end)


def test_code_editor_completions(document, comm):
    editor = CodeEditor(completions=['foo', {'value': 'bar', 'meta': 'column'}])
    model = editor.get_root(document, comm=comm)
    assert model.data.completions == [{'value': 'foo'}, {'value': 'bar', 'meta': 'column'}]
    editor.completions = lambda prefix: [prefix + 'bar']
    assert model.data.completions == 'python'
    editor.completions = None
    assert model.data.completions is None


@pytest.mark.parametrize('items', [[1], [{}], [{'value': 'abc', 'meta': 1}]])
def test_code_editor_invalid_completions(items):
    with pytest.raises(ValueError):
        CodeEditor(completions=items)


@pytest.mark.parametrize('action', ['run', 'format'])
@pytest.mark.parametrize('transport', ['server', 'comm'])
async def test_code_editor_shortcut_waits_for_inflight_edit(server_document, comm, monkeypatch, action, transport):
    editor = CodeEditor(value='old', run_key='Ctrl-Enter', format_key='Shift-Alt-F')
    started = threading.Event()
    release = threading.Event()
    finished = threading.Event()
    seen = []
    process = editor._process_events

    def pause(events):
        started.set()
        assert release.wait(5)
        process(events)

    def record(event):
        seen.append((editor.value, editor.value_input))
        finished.set()

    monkeypatch.setattr(editor, '_process_events', pause)
    editor.param.watch(record, action)
    with config.set(nthreads=2):
        if transport == 'server':
            editor._server_change(server_document, 'ref', None, 'value', 'old', 'new')
            change, = state._change_callbacks[server_document].values()
            await change()
        else:
            editor._comm_change(server_document, 'ref', comm, None, 'value', 'old', 'new')
        try:
            assert started.wait(5)
            event = DataEvent(None, {'action': action})
            if transport == 'server':
                await editor._event_coroutine(server_document, event)
            else:
                editor._comm_event(server_document, event)
            # Let the free worker finish anything submitted ahead of this marker.
            state._thread_pool.submit(lambda: None).result(timeout=5)
        finally:
            release.set()
        assert finished.wait(5)
    assert seen == [('new', 'new')]


def test_code_editor_recovers_after_failed_submit(document, comm):
    editor = CodeEditor()
    with config.set(nthreads=1):
        with patch.object(state._thread_pool, 'submit', side_effect=RuntimeError('shutdown')):
            with pytest.raises(RuntimeError, match='shutdown'):
                editor._comm_change(document, 'ref', comm, None, 'value', '', 'first')
        editor._comm_change(document, 'ref', comm, None, 'value', 'first', 'second')
        state._thread_pool.submit(lambda: None).result(timeout=5)
        assert editor.value == 'second'


def test_code_editor_completions_bypass_blocked_shortcut(document, comm):
    started = threading.Event()
    release = threading.Event()
    completed = threading.Event()
    edited = threading.Event()

    def run(event):
        started.set()
        assert release.wait(5)

    def complete(prefix):
        completed.set()
        return []

    editor = CodeEditor(run_key='Ctrl-Enter', completions=complete)
    editor.param.watch(run, 'run')
    editor.param.watch(lambda event: edited.set(), 'value')
    with config.set(nthreads=2):
        editor._comm_event(document, DataEvent(None, {'action': 'run'}))
        try:
            assert started.wait(5)
            editor._comm_change(document, 'ref', comm, None, 'value', '', 'later')
            editor._comm_event(document, DataEvent(None, {'action': 'complete', 'prefix': '', 'request': 1}))
            assert completed.wait(5)
            assert not edited.is_set()
        finally:
            release.set()
        assert edited.wait(5)
    assert editor.value == 'later'


@pytest.mark.parametrize('action', ['run', 'format'])
def test_code_editor_readonly_shortcut(action):
    """A client event cannot trigger a configured shortcut on a read-only editor."""
    editor = CodeEditor(readonly=True, run_key='Ctrl-Enter', format_key='Shift-Alt-F')
    events = []
    editor.param.watch(events.append, action)
    editor._process_event(DataEvent(None, {'action': action}))
    assert not events


def test_code_editor_invalid_completion_result():
    """Callable results must satisfy the same constraints as static suggestions."""
    editor = CodeEditor(completions=lambda prefix: [1])
    with pytest.raises(ValueError, match='Completions must be strings or dicts'):
        editor._process_event(DataEvent(None, {'action': 'complete', 'prefix': 'a', 'request': '1'}))
