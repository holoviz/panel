import asyncio
import json
import os
import sys
import threading

from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
from contextvars import copy_context
from html import unescape
from io import StringIO
from subprocess import check_call
from textwrap import dedent

import bokeh.io as io
import pytest

from bokeh.application.handlers import code_runner
from bokeh.application.handlers.code import CodeHandler
from bokeh.document import Document

from panel.config import config
from panel.io.handlers import (
    FunctionHandler, NotebookHandler, PanelCodeRunner, ScriptHandler,
    _create_copy_button, _isolate_pyplot, _monkeypatch_io,
    _patch_ipython_display, _ScriptLock, capture_code_cell, extract_code,
    parse_notebook, run_app, set_env_vars,
)
from panel.io.logging import panel_logger
from panel.io.state import state
from panel.layout import Column
from panel.pane import Alert, Markdown
from panel.tests.util import mpl_available
from panel.theme.base import Design
from panel.viewable import ServableMixin
from panel.widgets import ButtonIcon

try:
    import nbformat
except Exception:
    nbformat = None  # type: ignore
nbformat_available = pytest.mark.skipif(nbformat is None, reason="requires nbformat")


md1 = """
```python
import panel as pn

pn.Row(1, 2, 3).servable()
```
"""

md2 = """
```{pyodide}
import panel as pn

pn.Row(1, 2, 3).servable()
```
"""

md3 = """
```python
import panel as pn
pn.extension()
```

My description

```python
pn.Row(1, 2, 3).servable()
```
"""

md4 = """
# My app

```python
import panel as pn
pn.extension(template='fast')

pn.Row(1, 2, 3).servable()
```
"""

code_statement = """
import panel"""

code_loop = """
for i in range(10):
    print(i)"""

code_expr_semicolon = """
1+1;"""

code_expr = """
1+1"""

code_expr_comment = """
1+1 # Some comment"""

code_multi_line = """
pd.read_csv(
    'test.csv'
)"""

code_function = """
def foo():
    # Comment
    return 1+1
"""

code_expr_multi_line_with_comment = """
(
  1 + 1 # Comment
)
"""

@pytest.fixture
def script_lock(monkeypatch):
    # Exercise the free-threaded path even on CI builds with the GIL.
    if hasattr(sys, '_is_gil_enabled') and not sys._is_gil_enabled():
        return code_runner._PROCESS_GLOBALS_LOCK
    lock = _ScriptLock()
    monkeypatch.setattr(code_runner, '_PROCESS_GLOBALS_LOCK', lock)
    return lock


def test_script_sessions_share_process_state(tmp_path, script_lock, monkeypatch):
    """The first session can finish while another still needs the script's globals."""
    path = tmp_path / 'app.py'
    path.write_text(dedent('''
        import sys
        import panel as pn
        import bokeh.io as io

        doc = io.curdoc()
        pn.extension('tabulator', sizing_mode=doc.mode)
        assert 'tabulator' in pn.state._extensions
        doc.started.set()
        assert doc.finish.wait(10)
        io.show(doc.mode)
        doc.result = (pn.state.curdoc, pn.config.sizing_mode, sys.argv, sys.path[:2])
    '''))
    outside = []
    monkeypatch.setattr(io, 'show', outside.append)
    docs = [Document(), Document()]
    handlers = [ScriptHandler(filename=path, argv=['--flag']) for _ in docs]
    for doc, handler, mode in zip(docs, handlers, ['stretch_width', 'fixed']):
        doc.mode = mode
        doc.shown = []
        handler._loggers['show'] = doc.shown.append
        doc.started = threading.Event()
        doc.finish = threading.Event()
    old_path, old_argv, old_show = sys.path.copy(), sys.argv.copy(), io.show
    old_cwd = os.getcwd()
    with ThreadPoolExecutor(max_workers=2) as pool:
        try:
            first = pool.submit(handlers[0].modify_document, docs[0])
            assert docs[0].started.wait(5)
            second = pool.submit(handlers[1].modify_document, docs[1])
            assert docs[1].started.wait(5)
            io.show('outside')
            monkeypatch.chdir(tmp_path)
            docs[0].finish.set()
            first.result(timeout=5)
            assert os.path.samefile(os.getcwd(), tmp_path)
            assert io.show is not old_show
        finally:
            for doc in docs:
                doc.finish.set()
        second.result(timeout=5)
    assert outside == ['outside']
    for doc in docs:
        assert doc.shown == [doc.mode]
        assert doc.result == (doc, doc.mode, ['app.py', '--flag'], [str(tmp_path), old_path[0]])
    assert sys.path == old_path
    assert sys.argv == old_argv
    assert io.show is old_show
    assert os.getcwd() == old_cwd


def test_script_error_visible_to_module_creator(tmp_path):
    runner = PanelCodeRunner("raise ValueError('worker failed')", tmp_path / 'app.py', [])
    module = runner.new_module()
    with ThreadPoolExecutor(max_workers=1) as pool:
        pool.submit(runner.run, module).result(timeout=5)

    assert runner.failed
    assert 'worker failed' in runner.error
    assert 'ValueError: worker failed' in runner.error_detail


@pytest.mark.parametrize('before_run', [True, False])
def test_script_session_errors_are_independent(tmp_path, script_lock, before_run):
    """Bokeh checks failed after modify_document, even if a peer has since started."""
    path = tmp_path / 'app.py'
    path.write_text(dedent('''
        from bokeh.io import curdoc
        doc = curdoc()
        if doc.fail:
            raise ValueError('bad session')
        doc.pause()
        doc.title = 'finished'
    '''))
    handler = ScriptHandler(filename=path)
    good, bad = Document(), Document()
    good.fail, bad.fail = False, True
    started, finish = threading.Event(), threading.Event()

    def pause():
        started.set()
        assert finish.wait(10)

    good.pause = pause

    def succeed():
        if before_run:
            module = handler._runner.new_module()
            pause()
            run_app(handler, module, good)
        else:
            handler.modify_document(good)
        assert good.title == 'finished'
        assert not handler.failed
        assert handler.error is handler.error_detail is None
        assert handler.url_path() == '/app'
        handler.modify_document(good)

    with ThreadPoolExecutor(max_workers=1) as pool:
        other = pool.submit(succeed)
        try:
            assert started.wait(5)
            handler.modify_document(bad)
        finally:
            finish.set()
        other.result(timeout=5)
    assert handler.failed
    assert 'bad session' in handler.error
    assert 'ValueError: bad session' in handler.error_detail
    handler.modify_document(good)
    assert not handler.failed


def test_reload_preserves_script_lock():
    check_call([sys.executable, '-c', dedent('''
        import importlib
        import sys
        from bokeh.application.handlers import code_runner
        from panel.io import handlers

        sys._is_gil_enabled = lambda: False
        importlib.reload(handlers)
        lock = code_runner._PROCESS_GLOBALS_LOCK
        importlib.reload(handlers)
        assert code_runner._PROCESS_GLOBALS_LOCK is lock
        with handlers._script_state('app.py', []):
            assert not lock._exclusive
    ''')])


@pytest.mark.parametrize(('runner_type', 'filename', 'args', 'settings'), [
    (PanelCodeRunner, 'other.py', [], {}),
    (PanelCodeRunner, 'app.py', ['different'], {}),
    (code_runner.CodeRunner, 'app.py', [], {}),
    (PanelCodeRunner, 'app.py', [], {'autoreload': True}),
    (PanelCodeRunner, 'app.py', [], {'profiler': 'pyinstrument'}),
])
def test_queued_script_runs_before_later_sessions(tmp_path, script_lock, monkeypatch, runner_type, filename, args, settings):
    """A different app or an exclusive run cannot be starved by new sessions."""
    path = tmp_path / 'app.py'
    first = PanelCodeRunner('pass', path, [])
    other = runner_type('pass', tmp_path / filename, args)
    later = PanelCodeRunner('pass', path, [])
    order = []
    waiting = threading.Event()
    wait = script_lock._condition.wait

    def signal_wait(*args, **kwargs):
        waiting.set()
        return wait(*args, **kwargs)

    monkeypatch.setattr(script_lock._condition, 'wait', signal_wait)

    def check(label):
        order.append((label, sys.argv.copy()))

    futures = []

    def queue_sessions():
        with config.set(**settings):
            futures.append(pool.submit(other.run, other.new_module(), lambda: check('other')))
            assert waiting.wait(5)
        waiting.clear()
        futures.append(pool.submit(later.run, later.new_module(), lambda: check('later')))
        assert waiting.wait(5)
        check('first')

    with ThreadPoolExecutor(max_workers=2) as pool:
        first.run(first.new_module(), queue_sessions)
        for future in futures:
            future.result(timeout=5)
    for runner in (first, other, later):
        assert not runner.failed, runner.error
    assert order == [('first', ['app.py']), ('other', [filename, *args]), ('later', ['app.py'])]


def test_nested_script_during_shared_run(tmp_path, script_lock):
    """A reentrant call can share the patch but cannot replace it under another session."""
    path = tmp_path / 'app.py'
    outer = PanelCodeRunner('pass', path, [])
    peer = PanelCodeRunner('pass', path, [])
    inner = PanelCodeRunner('pass', path, [])
    different = PanelCodeRunner('pass', tmp_path / 'other.py', [])
    started, finish = threading.Event(), threading.Event()

    def hold():
        started.set()
        assert finish.wait(10)

    def nested():
        future = pool.submit(peer.run, peer.new_module(), hold)
        try:
            assert started.wait(5)
            inner.run(inner.new_module())
            with pytest.raises(RuntimeError, match='Cannot switch script state'):
                different.run(different.new_module())
        finally:
            finish.set()
        future.result(timeout=5)

    with ThreadPoolExecutor(max_workers=1) as pool:
        outer.run(outer.new_module(), nested)
    assert not outer.failed, outer.error
    assert inner.ran and not peer.failed


def test_script_runner_restores_state_on_error(tmp_path, script_lock):
    old_path, old_argv, old_cwd = sys.path.copy(), sys.argv.copy(), os.getcwd()
    runner = PanelCodeRunner('import sys; sys.path.clear(); sys.argv.clear()', tmp_path / 'app.py', [])

    def fail():
        os.chdir(tmp_path)
        raise ValueError('post_check failed')

    runner.run(runner.new_module(), fail)
    assert runner.ran and runner.failed
    assert 'post_check failed' in runner.error
    assert sys.path == old_path
    assert sys.argv == old_argv
    assert os.getcwd() == old_cwd


@pytest.mark.parametrize('runner_type', [PanelCodeRunner, code_runner.CodeRunner])
def test_nested_script_runner(tmp_path, runner_type, script_lock):
    outer = PanelCodeRunner('pass', tmp_path / 'outer.py', [])
    inner = runner_type('import sys; args = sys.argv', tmp_path / 'inner.py', ['value'])
    module = inner.new_module()

    def nested():
        inner.run(module)
        assert sys.argv == ['outer.py']

    outer.run(outer.new_module(), nested)
    assert not outer.failed and not inner.failed
    assert module.args == ['inner.py', 'value']


def test_extract_panel_block():
    f = StringIO(md1)
    assert extract_code(f) == "import panel as pn\n\n\n\npn.Row(1, 2, 3).servable()\n"

def test_extract_pyodide_block():
    f = StringIO(md2)
    assert extract_code(f) == "import panel as pn\n\n\n\npn.Row(1, 2, 3).servable()\n"

def test_extract_description_block():
    f = StringIO(md3)
    assert extract_code(f) == "import panel as pn\n\npn.extension()\n\npn.pane.Markdown('\\nMy description\\n\\n').servable()\n\npn.Row(1, 2, 3).servable()\n"

def test_extract_title_block():
    f = StringIO(md4)
    assert extract_code(f) == "import panel as pn\n\npn.extension(template='fast')\n\n\n\npn.Row(1, 2, 3).servable()\n\npn.state.template.title = 'My app'"

def test_capture_code_cell_statement():
    assert capture_code_cell({'id': 'foo', 'source': code_statement}) == ['', 'import panel']

def test_capture_code_cell_loop():
    assert capture_code_cell({'id': 'foo', 'source': code_loop}) == ['', 'for i in range(10):\n    print(i)']

def test_capture_code_cell_expression_semicolon():
    assert capture_code_cell({'id': 'foo', 'source': code_expr_semicolon}) == ['', '1+1;']

def test_capture_code_cell_expression():
    assert capture_code_cell({'id': 'foo', 'source': code_expr}) == [
        '', """\
_pn__state._cell_outputs['foo'].append((1+1))
for _cell__out in _CELL__DISPLAY:
    _pn__state._cell_outputs['foo'].append(_cell__out)
_CELL__DISPLAY.clear()
_fig__out = _get__figure()
if _fig__out:
    _pn__state._cell_outputs['foo'].append(_fig__out)
"""]

def test_capture_code_cell_function():
    assert capture_code_cell({'id': 'foo', 'source': code_function}) == [
        '', 'def foo():\n    # Comment\n    return 1+1\n'
   ]

def test_capture_code_expression_multi_line_with_comment():
    assert capture_code_cell({'id': 'foo', 'source': code_expr_multi_line_with_comment}) == [
        '', """\
_pn__state._cell_outputs['foo'].append(((
  1 + 1 # Comment
)
))
for _cell__out in _CELL__DISPLAY:
    _pn__state._cell_outputs['foo'].append(_cell__out)
_CELL__DISPLAY.clear()
_fig__out = _get__figure()
if _fig__out:
    _pn__state._cell_outputs['foo'].append(_fig__out)
"""]


def test_capture_code_cell_multi_line_expression():
    assert capture_code_cell({'id': 'foo', 'source': code_multi_line}) == [
        '', """\
_pn__state._cell_outputs['foo'].append((pd.read_csv(
    'test.csv'
)))
for _cell__out in _CELL__DISPLAY:
    _pn__state._cell_outputs['foo'].append(_cell__out)
_CELL__DISPLAY.clear()
_fig__out = _get__figure()
if _fig__out:
    _pn__state._cell_outputs['foo'].append(_fig__out)
"""]

def test_capture_code_cell_expression_with_comment():
    assert capture_code_cell({'id': 'foo', 'source': code_expr_comment}) == [
        '', """\
_pn__state._cell_outputs['foo'].append((1+1))
for _cell__out in _CELL__DISPLAY:
    _pn__state._cell_outputs['foo'].append(_cell__out)
_CELL__DISPLAY.clear()
_fig__out = _get__figure()
if _fig__out:
    _pn__state._cell_outputs['foo'].append(_fig__out)
"""]


@nbformat_available
def test_parse_notebook_loads_layout():
    cell = nbformat.v4.new_code_cell('1+1', metadata={'panel-layout': 'foo'})
    nb = nbformat.v4.new_notebook(cells=[cell])
    sio = StringIO(nbformat.v4.writes(nb))
    nb, code, layout = parse_notebook(sio)

    assert layout == {cell.id: 'foo'}
    assert code.startswith(f"_pn__state._cell_outputs['{cell.id}'].append((1+1))")

@nbformat_available
def test_parse_notebook_markdown_escaped():
    cell = nbformat.v4.new_markdown_cell('This is a test of markdown terminated by a quote"')
    nb = nbformat.v4.new_notebook(cells=[cell])
    sio = StringIO(nbformat.v4.writes(nb))
    nb, code, layout = parse_notebook(sio)

    assert code == f"_pn__state._cell_outputs['{cell.id}'].append(\"\"\"This is a test of markdown terminated by a quote\\\"\"\"\")"

@nbformat_available
def test_parse_notebook_strips_line_magics():
    cell = nbformat.v4.new_code_cell('%load_ext autoreload\n%autoreload 2\nimport panel as pn\n%run ./other.ipynb\npn.Row(1)')
    nb = nbformat.v4.new_notebook(cells=[cell])
    sio = StringIO(nbformat.v4.writes(nb))
    nb, code, layout = parse_notebook(sio)

    assert code == f"""\
import panel as pn
_pn__state._cell_outputs['{cell.id}'].append((pn.Row(1)))
for _cell__out in _CELL__DISPLAY:
    _pn__state._cell_outputs['{cell.id}'].append(_cell__out)
_CELL__DISPLAY.clear()
_fig__out = _get__figure()
if _fig__out:
    _pn__state._cell_outputs['{cell.id}'].append(_fig__out)
"""


def test_overlapping_notebooks_restore_ipython_display(monkeypatch):
    """The first notebook can finish while another still needs the display hook."""
    ip_display = pytest.importorskip('IPython.display')
    calls = []
    original = calls.append
    monkeypatch.setattr(ip_display, 'display', original)

    with ExitStack() as first:
        first.enter_context(_patch_ipython_display())
        hook = ip_display.display
        with _patch_ipython_display():
            first.close()
            assert ip_display.display is hook
            ip_display.display('outside a notebook')

    assert ip_display.display is original
    assert calls == ['outside a notebook']


def _notebook_handler(tmp_path, name, source):
    path = tmp_path / f'{name}.ipynb'
    cell = nbformat.v4.new_code_cell(source)
    nbformat.write(nbformat.v4.new_notebook(cells=[cell]), path)
    return NotebookHandler(filename=str(path))


@pytest.mark.parametrize('first_out', [0, 1])
def test_overlapping_notebook_globals(monkeypatch, first_out):
    monkeypatch.delenv('MPLBACKEND', raising=False)
    outside = []
    original = outside.append
    monkeypatch.setattr(io, 'show', original)
    calls = [[], []]
    contexts = [copy_context(), copy_context()]
    stacks = [ExitStack(), ExitStack()]
    try:
        for i, ctx in enumerate(contexts):
            loggers = dict.fromkeys(CodeHandler._io_functions, calls[i].append)
            ctx.run(stacks[i].enter_context, _monkeypatch_io(loggers))
            ctx.run(stacks[i].enter_context, set_env_vars(MPLBACKEND='agg'))
        for i, ctx in enumerate(contexts):
            ctx.run(io.show, i)
        io.show('outside')
        contexts[first_out].run(stacks[first_out].close)
        remaining = 1 - first_out
        contexts[remaining].run(io.show, 'remaining')
        assert os.environ['MPLBACKEND'] == 'agg'
    finally:
        for ctx, stack in zip(contexts, stacks):
            ctx.run(stack.close)

    assert 'MPLBACKEND' not in os.environ
    assert io.show is original
    assert outside == ['outside']
    assert calls[first_out] == [first_out]
    assert calls[remaining] == [remaining, 'remaining']


def test_nested_notebook_globals(monkeypatch):
    monkeypatch.setenv('MPLBACKEND', 'svg')
    outer, inner = [], []
    outer_loggers = dict.fromkeys(CodeHandler._io_functions, outer.append)
    inner_loggers = dict.fromkeys(CodeHandler._io_functions, inner.append)
    with _monkeypatch_io(outer_loggers), set_env_vars(MPLBACKEND='agg'):
        show = io.show
        with _monkeypatch_io(inner_loggers), set_env_vars(MPLBACKEND='pdf'):
            assert os.environ['MPLBACKEND'] == 'pdf'
            show('inner')
        show('outer')
        assert os.environ['MPLBACKEND'] == 'agg'
    assert os.environ['MPLBACKEND'] == 'svg'
    assert outer == ['outer']
    assert inner == ['inner']


@nbformat_available
def test_notebook_globals_restored_after_render_error(tmp_path, monkeypatch):
    pytest.importorskip('nbconvert')
    handler = _notebook_handler(tmp_path, 'error', "'text'")
    original = io.show
    monkeypatch.setenv('MPLBACKEND', 'svg')

    def fail(doc, path):
        raise RuntimeError('render failed')

    monkeypatch.setattr(handler, '_render_template', fail)
    with pytest.raises(RuntimeError, match='render failed'):
        handler.modify_document(Document())
    assert (io.show, os.environ['MPLBACKEND']) == (original, 'svg')


@nbformat_available
def test_notebook_callback_after_run_uses_original_functions(tmp_path, monkeypatch):
    pytest.importorskip('nbconvert')
    ip_display = pytest.importorskip('IPython.display')
    calls = []
    monkeypatch.setattr(ip_display, 'display', calls.append)
    monkeypatch.setattr(io, 'show', calls.append)
    source = dedent("""
        from bokeh.io import curdoc, show
        from contextvars import copy_context
        from IPython.display import display as ip_display

        def callback():
            display('default')
            ip_display('imported')
            show('show')

        curdoc().ctx = copy_context()
        curdoc().callback = callback
    """)
    doc = Document()
    handler = _notebook_handler(tmp_path, 'callback', source)
    handler.modify_document(doc)
    with _patch_ipython_display(), _monkeypatch_io(handler._loggers):
        doc.ctx.run(doc.callback)
    assert calls == ['default', 'imported', 'show']


@nbformat_available
@pytest.mark.parametrize(('order', 'sidecar', 'reset', 'expected'), [
    (['c', 'b', 'a'], None, False, 'cba'),
    (['missing', 'c', 'b'], None, False, 'cba'),
    (['c', 'b', 'a'], ['b', 'c'], False, 'bca'),
    (['c', 'b', 'a'], None, True, ''),
    (['missing'], None, False, ''),
    ([], None, False, ''),
])
def test_notebook_layout_order(tmp_path, monkeypatch, order, sidecar, reset, expected):
    pytest.importorskip('nbconvert')
    cells = [nbformat.v4.new_code_cell(repr(key), id=key) for key in 'abc']
    nb = nbformat.v4.new_notebook(cells=cells, metadata={'panel-cell-order': order})
    path = tmp_path / 'order.ipynb'
    nbformat.write(nb, path)
    if sidecar is not None:
        (tmp_path / '.order.ipynb.layout').write_text(json.dumps({'order': sidecar}))
    if reset:
        monkeypatch.setattr(type(state), 'session_args', {'reset': [b'']})
    doc = Document()
    NotebookHandler(filename=str(path)).modify_document(doc)
    outputs = state._session_outputs[doc]
    assert list(state._templates[doc].layout) == [id(outputs[key]) for key in expected]


@nbformat_available
def test_notebook_script_is_exclusive(tmp_path, script_lock):
    pytest.importorskip('nbconvert')
    handler = _notebook_handler(tmp_path, 'exclusive', dedent('''
        from bokeh.application.handlers import code_runner
        from bokeh.io import curdoc
        curdoc().exclusive = code_runner._PROCESS_GLOBALS_LOCK._exclusive
    '''))
    doc = Document()
    handler.modify_document(doc)
    assert not handler.failed, handler.error
    assert doc.exclusive == 1


@nbformat_available
@mpl_available
def test_text_notebook_does_not_import_matplotlib(tmp_path):
    """The first pyplot import stays lazy even when notebook runs overlap."""
    pytest.importorskip('nbconvert')
    handler = _notebook_handler(tmp_path, 'text', "'text'")
    check_call([sys.executable, '-c', dedent("""\
        import sys
        from bokeh.document import Document
        from panel.io.handlers import NotebookHandler, _isolate_pyplot, _NotebookFigures, get_figure

        handler = NotebookHandler(filename=sys.argv[1])
        handler.modify_document(Document())
        assert not handler.failed, handler.error
        assert 'matplotlib' not in sys.modules
        assert not any(isinstance(f, _NotebookFigures) for f in sys.meta_path)

        with _isolate_pyplot():
            with _isolate_pyplot():
                import matplotlib
                matplotlib.use('Agg')
                import matplotlib.pyplot as plt
                plt.title('first')
                assert get_figure() is plt.gcf()
            assert not plt.get_fignums()
        assert not plt.get_fignums()
        assert not any(isinstance(f, _NotebookFigures) for f in sys.meta_path)
    """), handler._runner.path])


@mpl_available
async def test_pyplot_callback_after_run_uses_original_registry():
    import matplotlib.pyplot as plt

    loop = asyncio.get_running_loop()
    result = loop.create_future()
    outside = plt.figure()
    try:
        with _isolate_pyplot():
            plt.figure()
            loop.call_soon(lambda: result.set_result(plt.gcf()))
        with _isolate_pyplot():
            assert await result is outside
    finally:
        plt.close(outside)


@nbformat_available
@mpl_available
def test_notebook_handler_restores_pyplot_after_error(tmp_path):
    pytest.importorskip('nbconvert')
    from matplotlib._pylab_helpers import Gcf

    original = Gcf.figs
    source = "import matplotlib.pyplot as plt\nplt.figure()\nraise ValueError('cell failed')"
    handler = _notebook_handler(tmp_path, 'error', source)
    handler.modify_document(Document())
    assert handler.failed and 'cell failed' in handler.error
    assert vars(Gcf)['figs'] is original


@nbformat_available
@mpl_available
def test_notebook_handler_does_not_capture_previous_figure(tmp_path):
    """A text-only notebook must not display a previous notebook's plot."""
    pytest.importorskip('nbconvert')
    import matplotlib.pyplot as plt
    first, second = Document(), Document()
    plot = "import matplotlib.pyplot as plt\nplt.figure()\nplt.title('first')\n'first'"
    _notebook_handler(tmp_path, 'first', plot).modify_document(first)
    column, = state._session_outputs[first].values()
    figure = column[1].object
    try:
        assert figure.axes[0].get_title() == 'first'
        _notebook_handler(tmp_path, 'second', "'second'").modify_document(second)
        column, = state._session_outputs[second].values()
        assert [pane.object for pane in column] == ['second']
    finally:
        plt.close(figure)


@nbformat_available
@pytest.mark.parametrize('plot', [False, pytest.param(True, marks=mpl_available)])
def test_notebook_handler_concurrent_runs_render_their_own_outputs(tmp_path, monkeypatch, request, plot):
    """
    Two notebook sessions built concurrently must each render only their
    own cell outputs, even when one builds while the other renders.
    """
    pytest.importorskip('nbconvert')
    ip_display = pytest.importorskip('IPython.display')
    original = ip_display.display
    if plot:
        import matplotlib.pyplot as plt

        from matplotlib._pylab_helpers import Gcf

        original_figures = Gcf.figs
        outside = plt.figure()
        request.addfinalizer(lambda: plt.close(outside))
    handlers = {}
    for name in ('first', 'second'):
        source = f"display('{name}-display')\n'{name}-output'"
        if plot:
            source = f"import matplotlib.pyplot as plt\nplt.title('{name}')\n" + source
        if name == 'second':
            source = 'from IPython.display import display\n' + source
        handlers[name] = _notebook_handler(tmp_path, name, source)

    rendering, second_done = threading.Event(), threading.Event()
    render_template = NotebookHandler._render_template

    def paused_render(self, doc, path):
        if self is handlers['first']:
            rendering.set()
            assert second_done.wait(5)
        return render_template(self, doc, path)

    monkeypatch.setattr(NotebookHandler, '_render_template', paused_render)

    docs = {'first': Document(), 'second': Document()}

    with ThreadPoolExecutor(max_workers=1) as pool:
        first = pool.submit(handlers['first'].modify_document, docs['first'])
        try:
            assert rendering.wait(5)
            if plot:
                assert plt.gcf() is outside
            handlers['second'].modify_document(docs['second'])
        finally:
            second_done.set()
            first.result(timeout=5)

    assert ip_display.display is original
    if plot:
        assert vars(Gcf)['figs'] is original_figures
        assert plt.gcf() is outside
        assert not outside.axes
    for name, doc in docs.items():
        rendered = [obj.object for column in state._session_outputs[doc].values() for obj in column]
        if plot:
            assert rendered.pop().axes[0].get_title() == name
        assert rendered == [f'{name}-output', f'{name}-display']


def test_create_copy_button():
    """Test that _create_copy_button creates a ButtonIcon with correct properties."""


    # Full error text from the user's example
    full_error_text = """Exception: bla bla bla."""

    # Create the copy button
    copy_button = _create_copy_button(full_error_text)

    # Test that it's a ButtonIcon widget
    assert isinstance(copy_button, ButtonIcon)

    # Test the button properties
    assert copy_button.icon == "clipboard"

    # Test the styling
    styles = copy_button.styles
    assert styles['position'] == 'absolute'


XSS_PAYLOAD = '<img src=x onerror=alert(1)>'


@pytest.fixture
def served(monkeypatch):
    objs = []
    monkeypatch.setattr(ServableMixin, 'servable', lambda self, *args, **kwargs: objs.append(self))
    return objs


def test_function_handler_error_renders_escaped_text(served):
    def app(doc):
        raise KeyError(XSS_PAYLOAD)

    with config.set(autoreload=True):
        FunctionHandler(app).modify_document(Document())

    assert served
    alert = served[0]
    assert isinstance(alert, Alert)
    assert alert.escape
    assert alert.object.startswith('Traceback (most recent call last):')
    assert alert.object.endswith(f"KeyError: {XSS_PAYLOAD!r}\n")
    assert XSS_PAYLOAD not in unescape(alert._transform_object(alert.object)['object'])


def test_function_handler_error_hides_traceback_in_production(served, caplog, monkeypatch):
    monkeypatch.setattr(panel_logger, 'propagate', True)
    detail = 'Private startup details'

    def app(doc):
        raise RuntimeError(detail)

    FunctionHandler(app).modify_document(Document())

    assert 'Traceback (most recent call last):' in caplog.text
    assert f'RuntimeError: {detail}' in caplog.text
    assert len(served) == 1
    alert = served[0]
    assert isinstance(alert, Alert)
    assert alert.escape
    assert alert.object == 'An error occurred while loading the application.'


def test_autoreload_error_renders_escaped_text(served, tmp_path):
    app = tmp_path / 'app.py'
    app.write_text(f"raise KeyError({XSS_PAYLOAD!r})")
    with config.set(autoreload=True):
        ScriptHandler(filename=str(app)).modify_document(Document())

    alert = served[0][0]
    assert isinstance(alert, Alert)
    assert alert.escape
    assert alert.object.startswith(f"KeyError: {XSS_PAYLOAD!r}\n\nTraceback")
    assert XSS_PAYLOAD not in unescape(alert._transform_object(alert.object)['object'])


def test_autoreload_error_strips_ansi_codes(served, tmp_path):
    app = tmp_path / 'app.py'
    app.write_text("raise ValueError('\\033[1mbold\\033[0m')")
    with config.set(autoreload=True):
        ScriptHandler(filename=str(app)).modify_document(Document())

    alert = served[0][0]
    assert alert.object.startswith("ValueError: bold\n")
    assert '\033' not in alert.object


def test_script_syntax_error_renders_escaped_text(served, tmp_path):
    app = tmp_path / 'app.py'
    app.write_text(f"x = ({XSS_PAYLOAD}")
    with config.set(autoreload=True):
        ScriptHandler(filename=str(app)).modify_document(Document())

    alert = served[0]
    assert isinstance(alert, Alert)
    assert alert.escape
    assert alert.object.startswith('Invalid syntax in')
    assert XSS_PAYLOAD in alert.object
    assert XSS_PAYLOAD not in unescape(alert._transform_object(alert.object)['object'])


_role_calls: list[tuple[tuple, dict]] = []


def _record_traceback(*args, **kwargs):
    _role_calls.append((args, kwargs))
    return Markdown('error')


class _RoleDesign(Design):

    component_roles = {'traceback': _record_traceback}


@pytest.fixture
def role_design():
    _role_calls.clear()
    with config.set(design=_RoleDesign):
        yield _role_calls


def test_autoreload_error_classic_has_copy_button(served, tmp_path):
    app = tmp_path / 'app.py'
    app.write_text("raise ValueError('bad')")
    with config.set(autoreload=True, design=None):
        ScriptHandler(filename=str(app)).modify_document(Document())

    container = served[0]
    assert isinstance(container, Column)
    alert, button = container
    assert isinstance(alert, Alert)
    assert isinstance(button, ButtonIcon)
    assert alert.styles == {'position': 'relative', 'padding-right': '2.5rem'}


def test_autoreload_error_uses_design_role(served, tmp_path, role_design):
    app = tmp_path / 'app.py'
    app.write_text("raise ValueError('\\033[1mbad\\033[0m')")
    with config.set(autoreload=True):
        ScriptHandler(filename=str(app)).modify_document(Document())

    assert isinstance(served[0], Markdown)
    (args, kwargs), = role_design
    assert isinstance(args[0], ValueError)
    assert kwargs['title'] == 'ValueError: bad'
    assert kwargs['traceback'].startswith('Traceback (most recent call last):')
    assert '\033' not in kwargs['traceback']


def test_function_handler_error_uses_design_role(served, role_design):
    def app(doc):
        raise KeyError('missing')

    with config.set(autoreload=True):
        FunctionHandler(app).modify_document(Document())

    assert isinstance(served[0], Markdown)
    (args, kwargs), = role_design
    assert args == ()
    assert kwargs['traceback'].startswith('Traceback (most recent call last):')


def test_function_handler_error_production_uses_design_role(served, role_design):
    def app(doc):
        raise KeyError('private details')

    FunctionHandler(app).modify_document(Document())

    assert isinstance(served[0], Markdown)
    (args, kwargs), = role_design
    assert args == ()
    assert kwargs == {
        'message': 'An error occurred while loading the application.',
        'margin': 5,
        'sizing_mode': 'stretch_width',
    }


def test_script_syntax_error_uses_design_role(served, tmp_path, role_design):
    app = tmp_path / 'app.py'
    app.write_text("x = (")
    with config.set(autoreload=True):
        ScriptHandler(filename=str(app)).modify_document(Document())

    assert isinstance(served[0], Markdown)
    (args, kwargs), = role_design
    assert kwargs['title'].startswith('Invalid syntax in')
    assert 'SyntaxError' in kwargs['traceback']
