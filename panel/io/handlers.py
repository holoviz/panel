from __future__ import annotations

import ast
import json
import logging
import os
import pathlib
import re
import sys
import threading
import traceback
import typing as t
import urllib.parse as urlparse

from collections import OrderedDict, defaultdict, deque
from contextlib import ExitStack, contextmanager
from contextvars import ContextVar
from functools import partial, wraps

import bokeh.command.util

from bokeh.application.handlers import code_runner
from bokeh.application.handlers.code import CodeHandler
from bokeh.application.handlers.code_runner import (
    CodeRunner, _hold_process_globals, _patch_process_state,
)
from bokeh.application.handlers.function import (
    FunctionHandler as BokehFunctionHandler,
)
from bokeh.application.handlers.handler import Handler, handle_exception
from bokeh.io.doc import curdoc, patch_curdoc, set_curdoc as bk_set_curdoc
from bokeh.util.dependencies import import_required

from ..config import config
from .mime_render import MIME_RENDERERS
from .profile import profile_ctx
from .reload import record_modules
from .state import set_curdoc, state

if t.TYPE_CHECKING:
    from collections.abc import Callable, Iterator, Sequence
    from types import ModuleType

    from bokeh.core.types import PathLike
    from bokeh.document import Document
    from nbformat import NotebookNode

log = logging.getLogger('panel.io.handlers')

_ANSI_ESCAPE = re.compile(r'\033\[[0-9;]*m')

CELL_DISPLAY: list = []
_CELL_DISPLAY_RUN: ContextVar[_CellDisplay | None] = ContextVar('cell_display', default=None)
_DISPLAY_LOCK = threading.Lock()
_display_users = 0
_original_display: Callable[..., t.Any]
_FIGURE_LOCK = threading.Lock()
_FIGURE_MANAGERS: ContextVar[_FigureManagers] = ContextVar('figure_managers')
_IO_LOCK = threading.Lock()
_IO_LOGGERS: ContextVar[dict[str, Callable[..., None]] | None] = ContextVar('io_loggers', default=None)
_io_users = 0
_original_io: dict[str, t.Any] = {}
_ENV_LOCK = threading.Lock()
_env_overrides: dict[str, tuple[str | None, dict[object, str]]] = {}


def _cell_display() -> list:
    run = _CELL_DISPLAY_RUN.get()
    return CELL_DISPLAY if run is None else run


@contextmanager
def _patch_ipython_display():
    global _display_users, _original_display
    try:
        import IPython.display as ip_display
    except ImportError:
        yield
        return

    # Overlapping notebooks can finish in either order. Only the last one
    # can restore IPython's display function.
    with _DISPLAY_LOCK:
        if not _display_users:
            original = _original_display = ip_display.display

            @wraps(original)
            def dispatch(*args, **kwargs):
                run = _CELL_DISPLAY_RUN.get()
                if run is None or not run.active:
                    return original(*args, **kwargs)
                return display(*args, **kwargs)

            ip_display.display = dispatch
        _display_users += 1
    try:
        yield
    finally:
        with _DISPLAY_LOCK:
            _display_users -= 1
            if not _display_users:
                ip_display.display = _original_display
                del _original_display


def _dispatch_io(name, original, /, *args, **kwargs):
    loggers = _IO_LOGGERS.get()
    if loggers is None:
        return original(*args, **kwargs)
    return loggers.get(name, original)(*args, **kwargs)


@contextmanager
def _script_state(path: PathLike, argv: Sequence[str]) -> Iterator[None]:
    lock = code_runner._PROCESS_GLOBALS_LOCK
    if (
        hasattr(lock, 'run') and not config.autoreload and not config.profiler
        and _CELL_DISPLAY_RUN.get() is None
    ):
        with lock.run(path, argv):
            yield
    else:
        with _hold_process_globals(), _patch_process_state(path, argv):
            yield


@contextmanager
def _monkeypatch_io(loggers: dict[str, Callable[..., None]] | None) -> Iterator[None]:
    global _io_users
    if loggers is None:
        yield
        return
    import bokeh.io as io
    with _IO_LOCK:
        if not _io_users:
            for name in CodeHandler._io_functions:
                original = _original_io[name] = getattr(io, name)
                setattr(io, name, partial(_dispatch_io, name, original))
        _io_users += 1
    run = loggers.copy()
    token = _IO_LOGGERS.set(run)
    try:
        yield
    finally:
        # Scheduled callbacks retain the run's context after the token is reset.
        run.clear()
        _IO_LOGGERS.reset(token)
        with _IO_LOCK:
            _io_users -= 1
            if not _io_users:
                for name, original in _original_io.items():
                    setattr(io, name, original)
                _original_io.clear()


@contextmanager
def set_env_vars(**env_vars):
    run = object()
    with _ENV_LOCK:
        for var, value in env_vars.items():
            current = os.environ.get(var)
            if current != value:
                os.environ[var] = value
            _, overrides = _env_overrides.setdefault(var, (current, {}))
            overrides[run] = value
    try:
        yield
    finally:
        with _ENV_LOCK:
            for var in env_vars:
                original, overrides = _env_overrides[var]
                del overrides[run]
                if not overrides:
                    del _env_overrides[var]
                value = next(reversed(overrides.values()), original)
                if value is None:
                    os.environ.pop(var, None)
                elif os.environ.get(var) != value:
                    os.environ[var] = value


class _CellDisplay(list):
    active = True


class _FigureManagers(OrderedDict):
    active = True


class _NotebookFigures:
    def __init__(self):
        self.users = 0
        self.gcf = None

    def __get__(self, obj, owner):
        managers = _FIGURE_MANAGERS.get(None)
        if managers is None or not managers.active:
            return self.original
        return managers

    def find_spec(self, fullname, path, target=None):
        # Observe the first pyplot import without loading Matplotlib for text notebooks.
        if fullname == 'matplotlib.pyplot':
            self.install()
        return None

    def install(self):
        from matplotlib._pylab_helpers import Gcf

        # Implicit plots can modify another run's figure before we capture outputs.
        with _FIGURE_LOCK:
            if self.users and self.gcf is None:
                self.gcf = Gcf
                self.original = Gcf.figs
                Gcf.figs = self


_notebook_figures = _NotebookFigures()


@contextmanager
def _isolate_pyplot():
    figures = _notebook_figures
    with _FIGURE_LOCK:
        if not figures.users and 'matplotlib.pyplot' not in sys.modules:
            sys.meta_path.insert(0, figures)
        figures.users += 1
    managers = _FigureManagers()
    token = _FIGURE_MANAGERS.set(managers)
    try:
        if 'matplotlib.pyplot' in sys.modules:
            figures.install()
        yield
    finally:
        # Scheduled callbacks retain a copy of the run's context.
        managers.active = False
        managers.clear()
        _FIGURE_MANAGERS.reset(token)
        with _FIGURE_LOCK:
            figures.users -= 1
            if not figures.users:
                if figures in sys.meta_path:
                    sys.meta_path.remove(figures)
                if figures.gcf is not None:
                    figures.gcf.figs = figures.original
                    figures.gcf = None


def get_figure():
    managers = _FIGURE_MANAGERS.get(None)
    if not managers:
        return None
    fig = next(reversed(managers.values())).canvas.figure
    if fig.get_axes():
        return fig

def display(*args, **kwargs):
    cell_display = _cell_display()
    if isinstance(cell_display, _CellDisplay) and not cell_display.active:
        if 'IPython.display' in sys.modules:
            return sys.modules['IPython.display'].display(*args, **kwargs)
        return
    if kwargs.get('raw'):
        for arg in args:
            for mime_type in arg:
                if mime_type in MIME_RENDERERS:
                    out = MIME_RENDERERS[mime_type](arg[mime_type], {}, mime_type)
                    cell_display.append(out)
                    break
            else:
                cell_display.append(arg)
    else:
        cell_display.extend(args)

def extract_code(
    filehandle: t.IO, supported_syntax: tuple[str, ...] = ('{pyodide}', 'python')
) -> str:
    """
    Extracts Panel application code from a Markdown file.
    """
    inblock = False
    block_opener = None
    title = None
    markdown: list[str] = []
    out = []
    while True:
        line = filehandle.readline()
        if not line:
            # EOF
            break

        lsline = line.lstrip()
        if inblock:
            if lsline.startswith(block_opener):
                inblock = False
            else:
                out.append(line)
        elif lsline.startswith("```"):
            num_leading_backticks = len(lsline) - len(lsline.lstrip("`"))
            block_opener = '`'*num_leading_backticks
            syntax = line.strip()[num_leading_backticks:]
            if syntax in supported_syntax:
                if markdown:
                    md = ''.join(markdown)
                    markdown.clear()
                    if any('pn.extension' in o for o in out):
                        out.append(f"pn.pane.Markdown({md!r}).servable()\n")
                inblock = True
            else:
                markdown.append(line)
        elif line.startswith('# '):
            title = line[1:].lstrip()
        else:
            markdown.append(line)
    if markdown:
        md = ''.join(markdown)
        if any('pn.extension' in o for o in out):
            out.append(f"pn.pane.Markdown({md!r}).servable()\n")
    if title and any('template=' in o for o in out if 'pn.extension' in o):
        out.append(f'pn.state.template.title = {title.strip()!r}')
    return '\n'.join(out)


def capture_code_cell(cell):
    """
    Parses a code cell and generates wrapper code to capture the
    return value of the cell and any other outputs published inside
    the cell.
    """
    code = []
    if not len(cell['source']):
        return code

    source = cell['source'].split('\n')
    for line in source[:-1]:
        line = (line
            .replace('get_ipython().run_line_magic', '')
            .replace('get_ipython().magic', '')
        )
        code.append(line)
    cell_out = source[-1]

    # Expand last statement or expression until it can be parsed
    parses = False
    while not parses:
        try:
            if not cell_out.strip():
                raise SyntaxError
            ast.parse(cell_out)
            parses = True
        except SyntaxError:
            if not code:
                break
            cell_out = f'{code.pop()}\n{cell_out}'

    if not parses:
        # Skip cell if it cannot be parsed
        log.warning(
            "The following cell did not contain valid Python syntax "
            f"and was skipped:\n\n{cell['source']}"
        )
        return code
    elif cell_out.rstrip().endswith(';'):
        # Do not record output of cells ending in semi-colon
        code.append(cell_out)
        return code

    # Remove code comments
    if '#' in cell_out and not cell_out.count('\n'):
        try:
            # To not remove "#000000"
            cell_tmp = cell_out[:cell_out.index('#')].rstrip()
            ast.parse(cell_tmp)
            cell_out = cell_tmp
        except SyntaxError:
            pass

    # Use eval mode to check whether cell ends in a statement or an
    # expression that will be rendered
    try:
        ast.parse(cell_out, mode='eval')
    except SyntaxError:
        code.append(cell_out)
        return code

    # Capture cell outputs
    cell_id = cell['id']
    code.append(f"""\
_pn__state._cell_outputs[{cell_id!r}].append(({cell_out}))
for _cell__out in _CELL__DISPLAY:
    _pn__state._cell_outputs[{cell_id!r}].append(_cell__out)
_CELL__DISPLAY.clear()
_fig__out = _get__figure()
if _fig__out:
    _pn__state._cell_outputs[{cell_id!r}].append(_fig__out)
""")
    return code

def autoreload_handle_exception(handler, module, e):
    if not config.autoreload:
        handle_exception(handler, e)
        return

    # Print to console
    traceback.print_exception(e)

    from ..layout import Column
    from ..pane import Alert
    from ..theme.base import resolve_role

    # Clean up module
    del sys.modules[module.__name__]
    try:
        state.curdoc.modules._modules.remove(module)
    except ValueError:
        pass

    title = _ANSI_ESCAPE.sub('', f"{type(e).__name__}: {str(e)}")
    trace = _ANSI_ESCAPE.sub('', traceback.format_exc())
    error = resolve_role('traceback')(
        e, title=title, traceback=trace, margin=5, sizing_mode='stretch_width'
    )
    if isinstance(error, Alert):
        # The classic Alert has no copy button of its own
        error.styles = {'position': 'relative', 'padding-right': '2.5rem'}
        copy_button = _create_copy_button(f"{type(e).__name__}: {str(e)}\n\n{traceback.format_exc()}")
        error = Column(
            error,
            copy_button,
            margin=0,
            sizing_mode='stretch_width',
            styles={'position': 'relative'}
        )
    error.servable()

def _create_copy_button(full_error_text):
    from ..widgets import ButtonIcon
    copy_button = ButtonIcon(
        icon="clipboard",
        active_icon="check",
        # description="Copy error to clipboard", # disabled because it displays outside window
        size="1.5em",
        toggle_duration=2000,
        styles={
            'position': 'absolute',
            'top': '7px',
            'right': '3px',
            'z-index': '1000',
            'background-color': 'var(--panel-surface-color)',
            'color': 'var(--panel-on-surface-color)',
            'border-radius': '3px',
            'padding': '2px',
        }, height=25, width=23,
    )

    # Add JavaScript callback to handle clipboard copy
    copy_button.js_on_click(args={'error_text': full_error_text}, code="""
    const errorText = error_text;
    if (navigator.clipboard && navigator.clipboard.writeText) {
        navigator.clipboard.writeText(errorText).catch(err => {
            console.error('Failed to copy to clipboard:', err);
            // Fallback method
            fallbackCopyTextToClipboard(errorText);
        });
    } else {
        // Fallback for older browsers
        fallbackCopyTextToClipboard(errorText);
    }
    function fallbackCopyTextToClipboard(text) {
        const textArea = document.createElement('textarea');
        textArea.value = text;
        textArea.style.position = 'fixed';
        textArea.style.left = '-999999px';
        textArea.style.top = '-999999px';
        document.body.appendChild(textArea);
        textArea.focus();
        textArea.select();
        try {
            document.execCommand('copy');
        } catch (err) {
            console.error('Fallback copy failed:', err);
        }
        document.body.removeChild(textArea);
    }
    """)

    return copy_button

def run_app(handler, module, doc: Document, post_run=None, allow_empty: bool = False):
    try:
        old_doc = curdoc()
    except RuntimeError:
        old_doc = None
        bk_set_curdoc(doc)

    sessions: list[t.Any] = []

    def post_check():
        newdoc = state.curdoc
        # Do not let curdoc track modules when autoreload is enabled
        # otherwise it will erroneously complain that there is
        # a memory leak
        if config.autoreload:
            newdoc.modules._modules = []

        # script is supposed to edit the doc not replace it
        if newdoc is not doc:
            raise RuntimeError(f"{handler._origin} at '{handler._runner.path}' replaced the output document")

    try:
        state._launching.add(doc)
        with (
            _monkeypatch_io(getattr(handler, '_loggers', None)),
            patch_curdoc(doc),
            set_curdoc(doc),
            profile_ctx(config.profiler) as sessions,
            record_modules(handler=handler)
        ):
            runner = getattr(handler, '_runner', None)
            from ..theme.base import resolve_role
            if isinstance(handler, FunctionHandler):
                try:
                    handler._func(doc)
                except Exception as e:
                    log.exception('Error loading the application')
                    if config.autoreload:
                        error_message = ''.join(traceback.format_exception(None, e, e.__traceback__))
                        error_kwargs = {'traceback': error_message}
                    else:
                        error_kwargs = {'message': 'An error occurred while loading the application.'}
                    resolve_role('traceback')(
                        **error_kwargs, margin=5, sizing_mode='stretch_width'
                    ).servable()
            elif runner is None or module is None:
                if runner is None:
                    error, detail = 'Missing runner', 'Application handler did not provide a way to run the application.'
                    error_kwargs = {'title': error, 'message': detail}
                else:
                    error, detail = runner.error, runner.error_detail
                    error_kwargs = {'title': error, 'traceback': detail}
                resolve_role('traceback')(
                    **error_kwargs, margin=5, sizing_mode='stretch_width'
                ).servable()
            else:
                runner.run(module, post_check)
                if post_run:
                    post_run()
            if not doc.roots and not allow_empty and config.autoreload and doc not in state._templates:
                from ..pane import Alert
                Alert(
                    ('<b>Application did not publish any contents</b>\n\n<span>'
                     'Ensure you have marked items as servable or added models to '
                     'the bokeh document manually.'),
                    alert_type='danger', margin=5, sizing_mode='stretch_width'
                ).servable()
            doc.config.update(
                reconnect_session=config.reconnect == True,
                notifications=None,
                notify_connection_status=False
            )
    finally:
        if config.profiler and doc.session_context is not None:
            try:
                path = doc.session_context.request.path
                state._profiles[(path, config.profiler)] += sessions
                state.param.trigger('_profiles')
            except Exception:
                pass
        state._launching.remove(doc)
        if old_doc is not None:
            bk_set_curdoc(old_doc)

def parse_notebook(
    filename: str | os.PathLike | t.IO,
    preamble: list[str] | None = None
) -> tuple[NotebookNode, str, dict[str, t.Any]]:
    """
    Parses a notebook on disk and returns a script.

    Parameters
    ----------
    filename: str | os.PathLike
      The notebook file to parse.
    preamble: list[str]
      Any lines of code to prepend to the parsed code output.

    Returns
    -------
    nb: nbformat.NotebookNode
      nbformat dictionary-like representation of the notebook
    code: str
      The parsed and converted script
    cell_layouts: dict
      Dictionary containing the layout and positioning of cells.
    """
    nbconvert = import_required('nbconvert', 'The Panel notebook application handler requires nbconvert to be installed.')
    nbformat = import_required('nbformat', 'The Panel notebook application handler requires Jupyter Notebook to be installed.')

    class StripMagicsProcessor(nbconvert.preprocessors.Preprocessor):  # type: ignore
        """
        Preprocessor to convert notebooks to Python source while stripping
        out all magics (i.e IPython specific syntax).
        """

        _magic_pattern = re.compile(r'^\s*(?P<magic>%%?\w+)($|(\s+))')

        def strip_magics(self, source: str) -> str:
            """
            Given the source of a cell, filter out all cell and line magics.
            """
            filtered: list[str] = []
            for line in source.splitlines():
                match = self._magic_pattern.match(line)
                if match is None:
                    filtered.append(line)
                else:
                    msg = 'Stripping out IPython magic {magic} in code cell {cell}'
                    message = msg.format(cell=self._cell_counter, magic=match.group('magic'))
                    log.warning(message)
            return '\n'.join(filtered)

        def preprocess_cell(self, cell, resources, index):
            if cell['cell_type'] == 'code':
                self._cell_counter += 1
                cell['source'] = self.strip_magics(cell['source'])
            return cell, resources

        def __call__(self, nb, resources):
            self._cell_counter = 0
            return self.preprocess(nb,resources)

    preprocessors = [StripMagicsProcessor()]

    nb = nbformat.read(filename, nbformat.NO_CONVERT)
    exporter = nbconvert.NotebookExporter()

    for preprocessor in preprocessors:
        exporter.register_preprocessor(preprocessor)

    nb_string, _ = exporter.from_notebook_node(nb)
    nb = nbformat.reads(nb_string, 4)
    nb = nbformat.v4.upgrade(nb)

    cell_layouts = {}
    code = list(preamble or [])
    for cell in nb['cells']:
        cell_id = cell['id']
        cell_layouts[cell_id] = cell['metadata'].get('panel-layout', {})
        if cell['cell_type'] == 'code':
            cell_code = capture_code_cell(cell)
            code += cell_code
        elif cell['cell_type'] == 'markdown':
            md = ''.join(cell['source']).replace('"', r'\"')
            code.append(f'_pn__state._cell_outputs[{cell_id!r}].append("""{md}""")')
    code_string = '\n'.join(code)
    return nb, code_string, cell_layouts

#---------------------------------------------------------------------
# Handler classes
#---------------------------------------------------------------------

class FunctionHandler(BokehFunctionHandler):

    def modify_document(self, doc: Document) -> None:
        ''' Execute the configured ``func`` to modify the document.

        After this method is first executed, ``safe_to_fork`` will return
        ``False``.

        '''
        try:
            run_app(self, None, doc)
        except Exception as e:
            if self._trap_exceptions:
                handle_exception(self, e)
            else:
                raise
        finally:
            self._safe_to_fork = False


class _ScriptLock:
    """Share Bokeh's process patch between free-threaded sessions of one script."""

    def __init__(self, lock: threading.RLock | None = None):
        self._condition = threading.Condition(lock)
        self._waiting: deque[object] = deque()
        self._users: set[int] = set()
        self._exclusive = 0
        self._key: tuple[str, tuple[str, ...]] | None = None
        self._patch = ExitStack()

    def _wait(self, key: tuple[str, tuple[str, ...]] | None) -> None:
        # A queued app closes the group to later arrivals, even of the current app.
        ticket = object()
        self._waiting.append(ticket)
        try:
            self._condition.wait_for(lambda: self._waiting[0] is ticket and (
                not self._users or (not self._exclusive and key == self._key)
            ))
        finally:
            self._waiting.remove(ticket)
            self._condition.notify_all()

    def __enter__(self) -> None:
        thread = threading.get_ident()
        with self._condition:
            if thread not in self._users:
                self._wait(None)
                self._users.add(thread)
            elif len(self._users) > 1:
                # Two simultaneous upgrades would wait for each other forever.
                raise RuntimeError('Cannot switch script state while other sessions share it')
            self._exclusive += 1

    def __exit__(self, *exc: t.Any) -> None:
        with self._condition:
            self._exclusive -= 1
            if not self._exclusive:
                if self._key is None:
                    self._users.remove(threading.get_ident())
                self._condition.notify_all()

    @contextmanager
    def run(self, path: PathLike, argv: Sequence[str]) -> Iterator[None]:
        key = (os.fspath(path), tuple(argv))
        thread = threading.get_ident()
        with ExitStack() as run:
            with self._condition:
                if thread not in self._users:
                    self._wait(key)
                    if not self._users:
                        self._patch.enter_context(_patch_process_state(path, argv))
                        self._key = key
                    self._users.add(thread)
                    run.callback(self._leave, thread)
                elif len(self._users) == 1 or key != self._key:
                    # Only the sole user can temporarily replace the outer patch.
                    run.enter_context(self)
                    run.enter_context(_patch_process_state(path, argv))
            yield

    def _leave(self, thread: int) -> None:
        with self._condition:
            self._users.remove(thread)
            if not self._users:
                self._key = None
                self._condition.notify_all()
                self._patch.close()


# Bokeh 3.10 enters this lock as a context manager. Its own runners need
# exclusive access, even if the first Panel thread has already returned.
if (
    hasattr(sys, '_is_gil_enabled') and not sys._is_gil_enabled()
    and hasattr(code_runner._PROCESS_GLOBALS_LOCK, 'acquire')
):
    code_runner._PROCESS_GLOBALS_LOCK = _ScriptLock(code_runner._PROCESS_GLOBALS_LOCK)  # type: ignore[assignment]


class PanelCodeRunner(CodeRunner):

    def reset_run_errors(self) -> None:
        # new_module() may run on a different thread from run().
        if not hasattr(self, '_session'):
            self._session = threading.local()
        elif hasattr(self._session, 'failure'):
            del self._session.failure
        self._last_failure: Handler | None = None

    @property
    def _failure(self) -> Handler | None:
        # Threads that have not run the script can inspect its latest result.
        return getattr(self._session, 'failure', self._last_failure)

    @property
    def failed(self) -> bool:
        return self._code is None or self._failure is not None

    @property
    def error(self) -> str | None:
        if self._permanent_error is not None:
            return self._permanent_error
        failure = self._failure
        return None if failure is None else failure.error

    @property
    def error_detail(self) -> str | None:
        if self._permanent_error_detail is not None:
            return self._permanent_error_detail
        failure = self._failure
        return None if failure is None else failure.error_detail

    def run(self, module: ModuleType, post_check: Callable[[], None] | None = None) -> None:
        """
        Execute the configured source code in a module and run any post
        checks.

        See bokeh.application.handlers.code_runner for original implementation.
        """
        # XXX: self._code shouldn't be None at this point but types don't reflect this
        assert self._code is not None

        with _script_state(self._path, self._argv):
            failure = None
            try:
                exec(self._code, module.__dict__)
                if post_check:
                    post_check()
            except Exception as e:
                result = Handler()
                autoreload_handle_exception(result, module, e)
                if result.failed:
                    failure = result
            finally:
                self._session.failure = self._last_failure = failure
                self.ran = True


class PanelCodeHandler(CodeHandler):
    """Modify Bokeh documents by creating Dashboard from code.

    Additionally this subclass adds support for the ability to:

    - Log session launch, load and destruction
    - Capture document_ready events to track when app is loaded.
    - Add profiling support
    - Ensure that state.curdoc is set
    - Reload the application module if autoreload is enabled
    - Track modules loaded during app execution to enable autoreloading
    """

    def __init__(
        self,
        *,
        source: str | None = None,
        filename: PathLike, argv: Sequence[str] = [],
        package: ModuleType | None = None,
        runner: PanelCodeRunner | None = None
    ) -> None:
        Handler.__init__(self)

        if runner:
            self._runner = runner
        elif source is not None:
            self._runner = PanelCodeRunner(source, filename, list(argv), package=package)
        else:
            raise ValueError("Must provide source code to PanelCodeHandler")

        self._loggers = {}
        for f in PanelCodeHandler._io_functions:
            self._loggers[f] = self._make_io_logger(f)

    def url_path(self) -> str | None:
        if self.failed and not config.autoreload:
            return None

        # TODO should fix invalid URL characters
        return '/' + os.path.splitext(os.path.basename(self._runner.path))[0]

    def modify_document(self, doc: Document):
        if config.autoreload:
            path = self._runner.path
            argv = self._runner._argv
            handler = type(self)(filename=path, argv=argv)
            self._runner = handler._runner

        module = self._runner.new_module()

        # If no module was returned it means the code runner has some permanent
        # unfixable problem, e.g. the configured source code has a syntax error
        if module is None and not config.autoreload:
            return

        # One reason modules are stored is to prevent the module from being gc'd
        # before the document is. A symptom of a gc'd module is that its globals
        # become None. Additionally stored modules are used to provide correct
        # paths to custom models resolver.
        if module is not None:
            doc.modules.add(module)

        run_app(self, module, doc)

CodeHandler.modify_document = PanelCodeHandler.modify_document  # type: ignore


class ScriptHandler(PanelCodeHandler):
    """Modify Bokeh documents by creating Dashboard from a Python script.
    """


    _logger_text = "%s: call to %s() ignored when running scripts with the 'bokeh' command."

    _origin = "Script"

    def __init__(self, *, filename: PathLike, argv: list[str] = [], package: ModuleType | None = None) -> None:
        '''

        Keywords:
            filename (str) : a path to a Python source (".py") file

        '''
        with open(filename, encoding='utf-8') as f:
            source = f.read()

        super().__init__(source=source, filename=filename, argv=argv, package=package)

bokeh.application.handlers.directory.ScriptHandler = ScriptHandler  # type: ignore


class MarkdownHandler(PanelCodeHandler):
    """Modify Bokeh documents by creating Dashboard from a Markdown file.
    """

    _logger_text = "%s: call to %s() ignored when running Markdown files with the 'panel' command."

    _origin = "Markdown"

    def __init__(self, *args, **kwargs):
        '''

        Keywords:
            filename (str) : a path to a Markdown (".md") file

        '''
        if 'filename' not in kwargs:
            raise ValueError('Must pass a filename to Handler')
        filename = os.path.abspath(kwargs['filename'])
        with open(filename, encoding='utf-8') as f:
            code = extract_code(f)
        kwargs['source'] = code
        super().__init__(*args, **kwargs)


class NotebookHandler(PanelCodeHandler):
    """Modify Bokeh documents by creating Dashboard from a notebook file.
    """

    _imports = [
        'from panel import state as _pn__state',
        'from panel.io.handlers import _cell_display as _cell__display, display, get_figure as _get__figure',
        '_CELL__DISPLAY = _cell__display()\n'
    ]

    _logger_text = "%s: call to %s() ignored when running notebooks with the 'panel' command."

    _origin = "Notebook"

    def __init__(self, *, filename: PathLike, argv: list[str] = [], package: ModuleType | None = None) -> None:
        '''

        Keywords:
            filename (str) : a path to a Jupyter notebook (".ipynb") file

        '''
        self._load_layout(filename)
        super().__init__(source=self._parse(filename), filename=filename)
        self._stale = False

    def _parse(self, filename):
        nb, code, cell_layouts = parse_notebook(filename, preamble=self._imports)
        state._cell_layouts[self] = cell_layouts
        for cell_id, layout in self._layout.get('cells', {}).items():
            state._cell_layouts[self][cell_id] = layout
        self._nb = nb
        return code

    def _load_layout(self, filename):
        nb_path = pathlib.Path(filename)
        layout_path = nb_path.parent / f'.{nb_path.name}.layout'
        if layout_path.is_file():
            with open(layout_path) as f:
                self._layout = json.load(f)
        else:
            self._layout = {}
        return self._layout

    def _compute_layout(self, spec, panels):
        from ..pane import Plotly
        params = {}
        if 'width' in spec and 'height' in spec:
            params['sizing_mode'] = 'stretch_both'
        else:
            params['sizing_mode'] = 'stretch_width'
            if len(panels) == 1 and isinstance(panels[0], Plotly):
                params['min_height'] = 300
        return params

    def _render_template(self, doc, path):
        """Renders template containing cell outputs.

        Creates an EditableTemplate containing all cell outputs
        found in the notebook and lays them out according to the
        cell metadata (if present).

        Parameters
        -----------
        doc (Document)
            A ``Document`` to render the template into
        path (str):
            The path to the application code.
        """
        from ..config import config
        from ..layout import Column
        from ..pane import panel
        from .state import state

        config.template = 'editable'
        persist = state._jupyter_kernel_context
        editable = 'editable' in state.session_args
        reset = 'reset' in state.session_args
        if not (editable or persist):
            state.template.editable = False
        state.template.title = os.path.splitext(os.path.basename(path))[0].replace('_', ' ').title()

        layouts, outputs, cells = {}, {}, {}
        for cell_id, objects in state._cell_outputs.items():
            if reset:
                spec = {}
            elif cell_id in self._layout.get('cells', {}):
                spec = self._layout['cells'][cell_id]
            else:
                spec = state._cell_layouts[self].get(cell_id, {})
            panels = [panel(obj) for obj in objects if obj is not None]
            pout = Column(*panels, **self._compute_layout(spec, panels))
            for po in pout:
                po.sizing_mode = pout.sizing_mode
            outputs[cell_id] = pout
            layouts[id(pout)] = spec
            cells[cell_id] = id(pout)
            pout.servable()

        # Reorder outputs based on notebook metadata
        import nbformat
        nb = nbformat.read(self._runner._path, nbformat.NO_CONVERT)
        if 'order' in self._layout:
            cell_order = self._layout['order']
        else:
            cell_order = nb['metadata'].get('panel-cell-order', [])
        ordered = {}
        for cell_id in cell_order:
            if cell_id not in cells or reset:
                continue
            obj_id = cells[cell_id]
            ordered[obj_id] = layouts[obj_id]
        if ordered:
            for obj_id, spec in layouts.items():
                ordered.setdefault(obj_id, spec)

        # Set up state
        state.template.param.update(
            layout=ordered,
            local_save=not bool(state._jupyter_kernel_context)
        )
        if reset:
            def unset_reset():
                query = state.location.query_params
                query.pop('reset', None)
                search = urlparse.urlencode(query)
                state.location.search = f'?{search}' if search else ''
            state.onload(unset_reset)
        if persist:
            state.template.param.watch(self._update_position_metadata, 'layout')
        state._session_outputs[doc] = outputs

    def modify_document(self, doc: Document) -> None:
        """Run Bokeh application code to update a ``Document``

        Parameters
        -----------
        doc (Document) : a ``Document`` to update
        """
        path = self._runner._path
        if self._stale or config.autoreload:
            self._load_layout(path)
            source = self._parse(path)
            nodes = ast.parse(source, os.fspath(path))
            self._runner._code = compile(nodes, filename=path, mode='exec', dont_inherit=True)
            self._stale = False

        module = self._runner.new_module()

        # If no module was returned it means the code runner has some permanent
        # unfixable problem, e.g. the configured source code has a syntax error
        if module is None and not config.autoreload:
            return

        # One reason modules are stored is to prevent the module from being gc'd
        # before the document is. A symptom of a gc'd module is that its globals
        # become None. Additionally stored modules are used to provide correct
        # paths to custom models resolver.
        if module is not None:
            doc.modules.add(module)

        def post_run():
            if not (doc.roots or doc in state._templates or self._runner.error):
                self._render_template(doc, path)
            state._cell_outputs.clear()

        outputs_token = state._cell_outputs_run.set(defaultdict(list))
        capture = _CellDisplay()
        display_token = _CELL_DISPLAY_RUN.set(capture)
        try:
            with _patch_ipython_display():
                with set_env_vars(MPLBACKEND='agg'), _isolate_pyplot():
                    run_app(self, module, doc, post_run, allow_empty=True)
        finally:
            capture.active = False
            capture.clear()
            _CELL_DISPLAY_RUN.reset(display_token)
            state._cell_outputs_run.reset(outputs_token)

    def _update_position_metadata(self, event):
        """
        Maps EditableTemplate update events to cells in the original
        notebook and then overwrites notebook metadata with updated
        layout information.
        """
        nb = self._nb
        doc = event.obj._documents[-1]
        outputs = state._session_outputs[doc]
        cell_data, cell_ids = {}, {}
        for cell in nb['cells']:
            if cell['id'] in outputs:
                out = outputs[cell['id']]
                cell_ids[id(out)] = cell['id']
                spec = dict(event.new[id(out)])
                del spec['id']
                cell_data[cell['id']] = spec
        order = [cell_ids[obj_id] for obj_id in event.new]
        nb_layout = {
            'cells': cell_data,
            'order': order
        }
        nb_path = pathlib.Path(self._runner.path)
        path = nb_path.parent / f'.{nb_path.name}.layout'
        with open(path, 'w') as f:
            json.dump(nb_layout, f)
        self._stale = True

bokeh.application.handlers.directory.NotebookHandler = NotebookHandler  # type: ignore
