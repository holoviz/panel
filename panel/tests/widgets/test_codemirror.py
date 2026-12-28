import asyncio
import threading

from unittest.mock import Mock, patch

import pytest

from bokeh.document import Document

from panel import Param, config
from panel._extensions.codemirror._base import _apply_changes
from panel.io.logging import panel_logger
from panel.io.state import state
from panel.models.esm import DataEvent
from panel.widgets import CodeEditor, CodeMirror, CodeMirrorDiff
from panel.widgets.base import Widget


@pytest.mark.parametrize('cls', [CodeMirror, CodeMirrorDiff, CodeEditor])
def test_widget(cls, document, comm):
    widget = cls(value='alpha', label='Code', disabled=True)
    assert isinstance(widget, Widget)
    model = widget.get_root(document, comm=comm)
    assert model.data.label == 'Code'
    widget.name = 'Expression'
    assert widget.label == model.data.label == 'Expression'
    widget.label = 'Formula'
    assert widget.name == model.data.label == 'Formula'
    model.data.value = 'beta'
    assert widget.value == 'beta'
    assert model.disabled and model.data.disabled
    widget.disabled = False
    assert not model.disabled and not model.data.disabled


def test_default_palette_without_pygments(document, monkeypatch):
    monkeypatch.setattr('panel._extensions.codemirror._base.find_spec', lambda name: None)
    model = CodeMirror().get_root(document)
    assert any('light-dark(#f6f8fa, #0d1117)' in css for css in model.stylesheets if isinstance(css, str))


def test_aliases():
    editor = CodeEditor(disabled=True)
    assert editor.readonly
    editor.readonly = False
    assert not editor.disabled
    editor.disabled = True
    assert editor.readonly


def test_ace_indent_has_no_lower_bound():
    assert CodeEditor(indent=0).indent == 0


@pytest.mark.parametrize('kwargs', [
    {'selections': [{'anchor': -1}]}, {'selections': [{'head': 0}]}, {'selections': [{'anchor': True}]},
    {'decorations': [{'from': 0}]}, {'decorations': [{'from': 3, 'to': 2, 'class': 'x'}]},
    {'keymap': 'unknown'}, {'extensions': ['missing']}, {'selections': []}, {'indent': 0}, {'indent': -4},
    {'rulers': [True]}, {'rulers': [0]}, {'rulers': [-1]}, {'key_bindings': {'Mod-k': 42}}, {'key_bindings': {42: print}},
])
def test_invalid_options(kwargs):
    with pytest.raises(ValueError):
        CodeMirror(**kwargs)


@pytest.mark.parametrize('changes', [
    [{'from': -1}], [{'from': True}], [{'from': 1, 'to': 0}], [{'from': 0, 'to': 2}, {'from': 1}],
])
def test_invalid_change(changes):
    with pytest.raises(ValueError):
        CodeMirror().apply_changes(changes)


@pytest.mark.parametrize('cls, kwargs', [
    (CodeMirror, {'key_bindings': {'Command-Enter': print}}),
    (CodeMirror, {'key_bindings': {'Ctrl-k Super-x': print}}),
    (CodeEditor, {'run_key': 'Ctrl-Enter|Super-Enter'}),
    (CodeEditor, {'format_key': 'Unknown-Shift-F'}),
])
def test_invalid_key_modifier(cls, kwargs):
    with pytest.raises(ValueError, match='modifier'):
        cls(**kwargs)


def test_empty_shortcuts_disable_ace_events():
    editor = CodeEditor(run_key='', format_key='')
    events = []
    editor.param.watch(events.append, ['run', 'format'])
    for action in ('run', 'format'):
        editor._process_event(DataEvent(None, {'action': action}))
    assert not events
    with pytest.raises(ValueError, match='key'):
        CodeMirror(key_bindings={'': print})


@pytest.mark.parametrize('key', ['  ', 'Ctrl-', 'Ctrl', 'Shift-Alt', 'Ctrl-k  Ctrl-c', 'Ctrl-k Ctrl-'])
def test_missing_key(key):
    with pytest.raises(ValueError, match='key'):
        CodeMirror(key_bindings={key: print})
    with pytest.raises(ValueError, match='key'):
        CodeEditor(run_key=key)


def test_shortcut_alternatives():
    with pytest.raises(ValueError, match='key'):
        CodeEditor(format_key='Ctrl-Enter | ')
    CodeEditor(run_key=' Ctrl-Enter | Command-Enter ')
    CodeMirror(key_bindings={'Ctrl--': print, '-': print, 'Ctrl-k Ctrl-c': print})


def test_utf16_patch():
    changes = [{'from': 0, 'to': 0, 'insert': '🌍'}, {'from': 3, 'to': 4, 'insert': '!'}]
    assert _apply_changes('a🌎b', changes, 4) == '🌍a🌎!'
    assert _apply_changes('a🌎b', changes, 3) is None
    with pytest.raises(ValueError):
        _apply_changes('a', changes, 1)


def test_ascii_patch_with_unicode_insert():
    changes = [{'from': 1, 'to': 2, 'insert': '🌍'}, {'from': 3, 'to': 3, 'insert': '!'}]
    assert _apply_changes('abc', changes, 3) == 'a🌍c!'


@pytest.mark.parametrize('blocked', [False, True])
async def test_patch_order_after_cursor_update(server_document, monkeypatch, blocked):
    """A patch must not overtake one waiting for the document lock."""
    editor = CodeEditor(value='abc', run_key='Ctrl-Enter')
    model = editor.get_root(server_document)
    server_document.add_root(model)
    ticks = []
    runs = []
    editor.param.watch(lambda event: runs.append((editor.cursor, editor.value)), 'run')
    monkeypatch.setattr(server_document, 'add_next_tick_callback', ticks.append)
    monkeypatch.setattr(state, '_unblocked', lambda doc: not blocked)

    def send(pos, char):
        changes = [{'from': pos, 'to': pos, 'insert': char}]
        event = DataEvent(model, dict(action='patch', revision=0, length=3 + pos, commit=True, changes=changes))
        editor._server_event(server_document, event)

    editor._server_change(server_document, model.id, None, 'cursor', (0, 0), (0, 1))
    send(0, 'x')
    if blocked:
        assert editor.value == 'abc'
        assert editor.cursor == (0, 0)
        blocked = False
    change, = state._change_callbacks[server_document].values()
    await change()
    send(1, 'y')
    editor._server_event(server_document, DataEvent(model, {'action': 'run'}))
    while ticks:
        result = ticks.pop()()
        if asyncio.iscoroutine(result):
            await result
    assert editor.value == editor.value_input == 'xyabc'
    assert runs == [((0, 1), 'xyabc')]


def test_patch_log_omits_document(document, caplog, monkeypatch):
    monkeypatch.setattr(panel_logger, 'propagate', True)
    editor = CodeEditor(value='x' * 200_000)
    model = editor.get_root(document)
    document.add_root(model)
    changes = [{'from': 0, 'to': 0, 'insert': 'a'}]
    with caplog.at_level('DEBUG', logger=editor._logger.name):
        editor._process_event(DataEvent(model, dict(action='patch', revision=0, length=200_000, commit=True, changes=changes)))
    assert 'received events <patch: value_input, value>' in caplog.text
    assert editor.value.startswith('axx')
    assert editor.value not in caplog.text


def test_callback_configuration(document, comm):
    editor = CodeMirror(linter=lambda ctx: [], key_bindings={'Mod-k': lambda ctx: None})
    data = editor.get_root(document, comm=comm).data
    assert data._providers == dict(linter=1, completion_source=False, hover=False, keys=['Mod-k'])
    assert 'linter' not in data.properties()
    editor.linter = lambda ctx: []
    assert data._providers['linter'] == 2
    editor.linter = None
    assert not data._providers['linter']


def test_extension_registration(tmp_path, document, comm):
    with pytest.raises(ValueError, match='file'):
        CodeMirror.register_extension_module('dir', tmp_path)
    source = tmp_path / 'theme.js'
    with pytest.raises(FileNotFoundError):
        CodeMirror.register_extension_module('theme', source)
    source.write_text('export default () => []')
    CodeMirror.register_extension_module('theme', source)
    CodeMirror.register_extension_module('remote', 'https://example.org/editor.js')
    try:
        editor = CodeMirror(extensions=['theme', 'remote'])
        data = editor.get_root(document, comm=comm).data
        assert data._modules == [{'source': source.read_text()}, {'url': 'https://example.org/editor.js'}]
        with pytest.raises(ValueError, match='Unknown extension'):
            editor.extensions = ['missing']
        assert editor.extensions == ['theme', 'remote']
        editor.extensions = []
        assert data._modules == []
    finally:
        CodeMirror.unregister_extension_module('theme')
        CodeMirror.unregister_extension_module('remote')


def test_internal_parameters_hidden():
    assert repr(CodeMirror()) == 'CodeMirror()'
    CodeMirror.register_extension_module('hidden', 'https://example.org/hidden.js')
    try:
        editor = CodeMirror(linter=print, extensions=['hidden'])
    finally:
        CodeMirror.unregister_extension_module('hidden')
    controls = editor.controls().select(Widget)
    params = Param(editor).layout.select(Widget)
    for key in ('_revision', '_modules', '_providers'):
        assert key not in repr(editor)
        assert editor.param[key].label not in [w.label for w in controls + params]
    assert "extensions=['hidden']" in repr(editor)


@pytest.mark.parametrize('mode', ['scale_height', 'scale_both'])
def test_scaled_height(document, mode):
    model = CodeMirror(sizing_mode=mode).get_root(document)
    assert model.height is None
    assert model.width == (300 if mode == 'scale_height' else None)


def test_change_iterable():
    editor = CodeMirror()
    with pytest.raises(TypeError):
        editor.apply_changes([42])
    with patch.object(editor, '_send_msg') as send:
        editor.apply_changes(iter([{'from': 0, 'insert': 'x'}]))
    send.assert_called_once_with({'command': 'changes', 'changes': [{'from': 0, 'insert': 'x'}]})


@pytest.mark.parametrize('bad', [Mock(side_effect=RuntimeError), Mock(return_value=[None])])
def test_invalid_completion_releases_request(bad):
    editor = CodeEditor(completions=bad)
    event = DataEvent(None, dict(action='complete', prefix='x', request=1))
    with patch.object(editor, '_send_msg') as send, pytest.raises((ValueError, RuntimeError)):
        editor._process_event(event)
    send.assert_called_once_with({'command': 'complete', 'request': 1, 'items': []})


def request_event(kind, model=None, prefix=''):
    return DataEvent(model, dict(action='request', kind=kind, key='Mod-k', request=1, revision=0,
                                 prefix=prefix, pos=len(prefix), selections=[]))


@pytest.mark.parametrize('kind', ['completion_source', 'hover', 'linter', 'key'])
def test_sync_provider_exception_releases_request(kind):
    def fail(context):
        raise RuntimeError('callback failed')

    editor = CodeMirror(**({'key_bindings': {'Mod-k': fail}} if kind == 'key' else {kind: fail}))
    with patch.object(editor, '_send_msg') as send, patch('panel._extensions.codemirror.codemirror.state.execute') as execute:
        with pytest.raises(RuntimeError, match='callback failed'):
            editor._process_event(request_event(kind))
        execute.assert_not_called()
    send.assert_called_once_with({'command': 'reply', 'request': 1, 'result': None})


async def test_async_provider_exception_releases_request():
    async def fail(context):
        await asyncio.sleep(0)
        raise RuntimeError('callback failed')

    editor = CodeMirror(hover=fail)
    with patch.object(editor, '_send_msg') as send, patch('panel._extensions.codemirror.codemirror.state.execute') as execute:
        editor._process_event(request_event('hover'))
        with pytest.raises(RuntimeError, match='callback failed'):
            await execute.call_args.args[0]()
    send.assert_called_once_with({'command': 'reply', 'request': 1, 'result': None})


@pytest.mark.parametrize('kind', ['completion_source', 'hover', 'linter'])
def test_providers_bypass_blocked_edit(document, comm, kind):
    started, release, completed = threading.Event(), threading.Event(), threading.Event()
    contexts = []

    def provider(ctx):
        contexts.append(ctx)
        completed.set()

    def block(event):
        started.set()
        assert release.wait(5)

    editor = CodeMirror(**{kind: provider})
    model = editor.get_root(document, comm=comm)
    editor.param.watch(block, 'value')
    with config.set(nthreads=2):
        model.data.value = 'one'
        try:
            assert started.wait(5)
            model.data.value = 'two'
            editor._comm_event(document, request_event(kind, model, 'two'))
            assert completed.wait(2)
            assert contexts[0]['text'] == 'two'
        finally:
            release.set()


def test_provider_skips_replaced_document(document):
    provider = Mock()
    editor = CodeMirror(linter=provider)
    model = editor.get_root(document)
    event = request_event('linter', model)
    editor.value = 'replaced'
    with patch.object(editor, '_send_msg') as send:
        editor._process_event(event)
    provider.assert_not_called()
    send.assert_called_once_with({'command': 'reply', 'request': 1, 'result': None})


@pytest.mark.parametrize('cls', [CodeEditor, CodeMirror])
def test_patch_after_same_size_replacement_targets_only_sender(document, cls):
    editor = cls(value='abc')
    model = editor.get_root(document)
    document.add_root(model)
    other = Document()
    other.add_root(editor.get_root(other))
    edit = DataEvent(model, dict(action='patch', revision=0, length=3, commit=True, changes=[{'from': 1, 'to': 2, 'insert': '!'}]))
    editor.value = 'xyz'
    with patch.object(document.callbacks, 'send_event') as sender, patch.object(other.callbacks, 'send_event') as peer:
        editor._process_event(edit)
    assert editor.value == model.data.value == 'xyz'
    peer.assert_not_called()
    event, = sender.call_args.args
    assert event.model is model
    assert event.data['command'] == 'resync'
    assert event.data['revision'] > 0


def test_python_replacement_sends_one_copy(document):
    editor = CodeEditor(value='old')
    model = editor.get_root(document)
    document.add_root(model)
    changes = []
    document.on_change(lambda event: changes.append(event.attr) if event.model is model.data else None)
    editor.value = 'new'
    assert editor.value_input == model.data.value_input == model.data.value == 'new'
    assert changes == ['value', '_revision']
    assert model.data._revision == 1


def test_detached_patch_is_ignored(document):
    editor = CodeMirror(value='abc')
    model = editor.get_root(document)
    editor._cleanup(model)
    editor._process_event(DataEvent(model, dict(action='patch', revision=0, length=3, commit=True, changes=[])))
    assert editor.value == 'abc'


@pytest.mark.parametrize('reason', ['detached', 'stale', 'invalid'])
def test_rejected_patch_releases_provider_queue(document, reason):
    editor = CodeMirror(value='abc')
    model = editor.get_root(document)
    document.add_root(model)
    edit = DataEvent(model, dict(action='patch', revision=0, length=3, commit=True, changes=[]))
    assert editor._event_queues(edit) is not None
    assert editor._event_queues(request_event('hover', model)) is not None
    if reason == 'invalid':
        edit.data['changes'] = [{'from': 0, 'to': 4, 'insert': ''}]
        with pytest.raises(ValueError, match='Invalid document patch'):
            editor._process_event(edit)
    else:
        if reason == 'detached':
            editor._cleanup(model)
        else:
            edit.data['revision'] = -1
        editor._process_event(edit)
    assert editor._event_queues(request_event('hover', model)) is None


def test_patch_preserves_outer_change_guard(document):
    editor = CodeMirror(value='abc')
    model = editor.get_root(document)
    document.add_root(model)
    editor._changing[model.id] = ['language']
    edit = DataEvent(model, dict(action='patch', revision=0, length=3, commit=True, changes=[{'from': 1, 'to': 2, 'insert': '!'}]))
    editor._process_event(edit)
    assert editor.value == 'a!c'
    assert editor._changing[model.id] == ['language']
