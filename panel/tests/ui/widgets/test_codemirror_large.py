import statistics
import threading

import pytest

from panel.layout import Column
from panel.tests.util import serve_component, wait_until
from panel.widgets import Button, CodeEditor, CodeMirror

pytest.importorskip('playwright')
pytestmark = pytest.mark.ui


@pytest.mark.parametrize('cls', [CodeMirror, CodeEditor])
def test_large_document(page, cls, record_testsuite_property):
    """Measure keydown to next animation frame and check the websocket uses patches."""
    text = ('x' * 49 + '\n') * 100_000
    editor = cls(value=text)
    frames = []

    def track_frames(socket):
        socket.on('framesent', lambda message: frames.append(len(message)))
        socket.on('framereceived', lambda message: frames.append(len(message)))

    page.on('websocket', track_frames)
    serve_component(page, editor)
    content = page.locator('.cm-content')
    content.focus()
    content.evaluate('''el => {
      window.latencies = []
      el.addEventListener('keydown', () => {
        const start = performance.now()
        requestAnimationFrame(() => window.latencies.push(performance.now() - start))
      })
    }''')
    frames.clear()
    keys = 'abcdefghijklmnopqrstuvwxyz0123456789'
    page.keyboard.type(keys)
    page.wait_for_function('latencies.length === 36')
    expected = keys + text
    wait_until(lambda: editor.value == expected, page, timeout=15000)
    assert max(frames) < 10_000
    latencies = page.evaluate('window.latencies')
    record_testsuite_property(f'{cls.__name__}.median_ms', statistics.median(latencies))
    record_testsuite_property(f'{cls.__name__}.p95_ms', statistics.quantiles(latencies, n=20)[-1])
    record_testsuite_property(f'{cls.__name__}.largest_frame', max(frames))
    if cls is CodeEditor:
        assert editor.value_input == editor.value


def test_large_draft_with_windows_newlines(page):
    text = ('heading\r\n' + 'x' * 40 + '\r\n') * 5_000
    editor = CodeEditor(value=text, on_keyup=False, run_key='Mod-Enter')
    frames = []
    page.on('websocket', lambda socket: socket.on('framesent', lambda message: frames.append(len(message))))
    submitted = []
    editor.param.watch(lambda e: submitted.append(editor.value), 'run')
    serve_component(page, editor)
    page.locator('.cm-content').focus()
    frames.clear()
    page.keyboard.press('ArrowDown')
    page.keyboard.type('prefix')
    expected = text.replace('\r\n', '\n').replace('\nx', '\nprefixx', 1)
    wait_until(lambda: editor.value_input == expected, page)
    assert editor.value == text
    page.keyboard.press('ControlOrMeta+Enter')
    wait_until(lambda: submitted == [expected], page)
    assert editor.value == editor.value_input == expected
    assert max(frames) < 10_000


@pytest.mark.parametrize('cls', [CodeEditor, CodeMirror])
def test_first_patch_after_python_replacement(page, cls):
    editor = cls(value='a' * 200_000)
    replacement = 'b' * 200_000
    copies = []
    page.on('websocket', lambda socket: socket.on('framereceived', lambda msg: copies.append(str(msg).count(replacement))))
    replace = Button(label='Replace')
    replace.on_click(lambda event: setattr(editor, 'value', replacement))
    serve_component(page, Column(editor, replace))
    page.get_by_role('button', name='Replace').click()
    content = page.locator('.cm-content')
    wait_until(lambda: content.inner_text().startswith('b'), page)
    content.focus()
    page.keyboard.type('x')
    wait_until(lambda: editor.value == 'x' + replacement, page)
    assert sum(copies) == 1


@pytest.mark.parametrize('size', [0, 200_000])
def test_linter_reads_queued_edit(page, threads, size):
    started, release = threading.Event(), threading.Event()
    contexts = []
    text = 'bad' + '\n' * size

    def block(event):
        if event.new == 'bad1' + text[3:]:
            started.set()
            assert release.wait(5)

    def lint(ctx):
        contexts.append((ctx['prefix'], ctx['text'][:5], ctx['pos']))
        return [{'from': 0, 'to': 3, 'severity': 'warning', 'message': 'latest'}] if ctx['text'].startswith('bad12') else []

    editor = CodeMirror(value=text, linter=lint, debounce=20)
    editor.param.watch(block, 'value')
    requests = []
    page.on('websocket', lambda socket: socket.on('framesent', lambda message: requests.append(message)))
    serve_component(page, editor)
    page.locator('.cm-content').focus()
    page.keyboard.press('End')
    page.keyboard.type('1')
    try:
        wait_until(started.is_set, page)
        requests.clear()
        page.keyboard.type('2')
        wait_until(lambda: any('bad12' in str(msg) and 'linter' in str(msg) for msg in requests), page)
    finally:
        release.set()
    wait_until(lambda: any(prefix == 'bad12' for prefix, _, _ in contexts), page)
    assert contexts[-1] == ('bad12', 'bad12', 5)
    page.locator('.cm-lintRange-warning').wait_for()


def test_resync_after_stale_patch(page):
    text = 'x' * 200_000
    editor = CodeMirror(value=text)
    serve_component(page, editor)
    page.locator('.cm-content').focus()
    page.evaluate('''() => {
      const data = Object.values(Bokeh.index)[0].model.data
      data.setv({_revision: -1}, {sync: false})
    }''')
    page.keyboard.type('a')
    page.wait_for_function('Object.values(Bokeh.index)[0].model.data._revision === 0')
    assert page.evaluate('Object.values(Bokeh.index)[0].model.editor.state.doc.toString()') == text
    page.keyboard.press('Home')
    page.keyboard.type('b')
    wait_until(lambda: editor.value == 'b' + text, page)


def test_slow_callback_does_not_replay_edits(page, threads):
    text = '🌎' * 110_000
    editor = CodeMirror(value=text)
    started, release = threading.Event(), threading.Event()
    seen = []

    def slow_change(event):
        seen.append(len(event.new))
        if len(seen) == 1:
            started.set()
            assert release.wait(5)

    editor.param.watch(slow_change, 'value')
    serve_component(page, editor)
    content = page.locator('.cm-content')
    content.focus()
    keys = 'thequickbrownfoxjumpsoverthelazydog'
    expected = keys + text
    page.keyboard.type(keys[0])
    try:
        wait_until(started.is_set, page)
        page.keyboard.type(keys[1:])
        assert content.inner_text().startswith(keys)
        assert seen == [len(text) + 1]
    finally:
        release.set()
    wait_until(lambda: seen[-1] == len(expected), page)
    assert seen == sorted(set(seen))
    assert editor.value == expected
    assert page.evaluate('Object.values(Bokeh.index)[0].model.editor.state.doc.toString()') == expected
