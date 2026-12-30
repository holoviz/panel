from __future__ import annotations

import logging

from pathlib import Path

import param

from panel.custom import _BundledJSComponent
from panel.io.document import _is_destroyed
from panel.io.state import state
from panel.layout import Card, HSpacer, Row

from .terminal import Terminal


class TermFormatter(logging.Formatter):

    def __init__(self, *args, only_last=True, **kwargs):
        """Optionally show just the last frame without caching exc_text on the shared record."""
        super().__init__(*args, **kwargs)
        self.only_last = only_last

    def format(self, record):
        record.message = record.getMessage()
        if self.usesTime():
            record.asctime = self.formatTime(record, self.datefmt)
        s = self.formatMessage(record)
        exc_text = None
        if record.exc_info:
            exc_text = super().formatException(record.exc_info)
            last = exc_text.rfind('File')
            if last > 0 and self.only_last:
                exc_text = exc_text[last:]
        if exc_text:
            if s[-1:] != "\n":
                s = s + "\n"
            s = s + exc_text
        if record.stack_info:
            if s[-1:] != "\n":
                s = s + "\n"
            s = s + self.formatStack(record.stack_info)
        return s


class CheckFilter(logging.Filter):
    """Count records belonging to the session displaying the debugger."""

    def add_debugger(self, debugger):
        self.debugger = debugger

    def filter(self, record):
        if not hasattr(self, 'debugger'):
            return True
        doc = state.curdoc
        models = self.debugger._models.copy()
        if doc and doc.session_context:
            session_id = doc.session_context.id
            docs = (model.document for model, _ in models.values() if model is not None)
            if not any(d and d.session_context and d.session_context.id == session_id for d in docs):
                return False
        # A model has no document both before add_root and during destroy hooks.
        elif models and all(
            model is not None and model.document is None and
            (view := state._views.get(ref)) is not None and _is_destroyed(view[2])
            for ref, (model, _) in models.items()
        ):
            return False
        self._update_debugger(record)
        return True

    def _update_debugger(self, record):
        if record.levelno >= logging.ERROR:
            self.debugger._number_of_errors += 1
        elif record.levelno >= logging.WARNING:
            self.debugger._number_of_warnings += 1
        else:
            self.debugger._number_of_infos += 1


class DebuggerButtons(_BundledJSComponent):
    """Clear the log or download a local copy."""

    clears = param.Integer(default=0, doc="""
        Number of times the user has requested a clear.""")

    debug_name = param.String(doc="""
        Base name of the downloaded text file.""")

    terminal_output = param.String(doc="""
        Log contents to save, linked in the browser.""")

    _linked_properties = ('clears',)
    _bundle = Terminal._bundle
    _esm = Path(__file__).with_suffix('.js')


class Debugger(Card):
    """Show Panel callback logs in a collapsible card and count messages by severity.

    By default the card shows only errors. To include your own messages,
    log to logging.getLogger('panel.callbacks') or supply logger_names.
    """

    formatter_args = param.Dict(
        default={'fmt': "%(asctime)s [%(name)s - %(levelname)s]: %(message)s"},
        precedence=-1, doc="""
        Keyword arguments for logging.Formatter, such as fmt and datefmt.""")

    level = param.Integer(default=logging.ERROR, doc="""
        Minimum logging level displayed and counted by the debugger.""")

    logger_names = param.List(default=['panel'], item_type=str, bounds=(1, None), precedence=-1, doc="""
        Names of the loggers to listen to.""")

    only_last = param.Boolean(default=True, doc="""
        Show only the last stack frame of each exception instead of its full traceback.""")

    _number_of_errors = param.Integer(bounds=(0, None), precedence=-1)
    _number_of_warnings = param.Integer(bounds=(0, None), precedence=-1)
    _number_of_infos = param.Integer(bounds=(0, None), precedence=-1)

    _rename = dict(Card._rename, _number_of_errors=None, _number_of_warnings=None, _number_of_infos=None,
                   only_last=None, level=None, formatter_args=None, logger_names=None)
    _stylesheets = ["""
.debugger-card-header {
  align-items: center;
  text-align: left;
  background-color: rgba(0, 0, 0, 1) !important;
  color: rgba(255, 255, 255, 1);
  border-radius: 0rem;
  display: inline-flex;
  justify-content: start;
  width: 100%;
}

.debugger-card-button {
  background-color: transparent;
  color: rgba(255, 255, 255, 1);
  margin-left: 0.5em;
}
"""]

    def __init__(self, **params):
        super().__init__(**params)
        self.button_css_classes = ['debugger-card-button']
        self.css_classes = ['debugger-card']
        self.header_css_classes = ['debugger-card-header']
        self.title_css_classes = ['debugger-card-title']
        # The title's HTML pane has its own shadow root inside the black header.
        if self._header is not None and not self.header_color:
            self._header.stylesheets = [':host(.debugger-card-title) h3 {color:white;overflow-wrap:break-word}']

        height = self.height or self.min_height
        self.terminal = Terminal(
            min_height=200, sizing_mode='stretch_width' if self.height else 'stretch_both',
            label=self.name, margin=0, height=(height-70) if height else None
        )
        self.stream_handler = logging.StreamHandler(self.terminal)
        self.stream_handler.terminator = "  \n"
        self.stream_handler.setLevel(self.level)
        self._update_formatter()
        log_filter = CheckFilter()
        log_filter.add_debugger(self)
        self.stream_handler.addFilter(log_filter)
        self._attached = set()
        self._attach_handler()
        self.param.watch(self._change_loggers, 'logger_names')

        self.param.watch(self.update_log_counts, ['_number_of_errors', '_number_of_warnings', '_number_of_infos'])
        self.btns = DebuggerButtons(debug_name=self.param.name, width=50, height=25)
        # The initial document may already contain the latest output. Use separate
        # links because Panel deduplicates callbacks by link ID on the data model.
        sync = 'target.data.setv({terminal_output: source.history}, {sync: false})'
        for prop in ('_ready', 'output'):
            self.terminal.jslink(self.btns, code={prop: sync})
        self.btns.jslink(self.terminal, code={'clears': 'target._clears += 1'})
        self.terminal.param.watch(self.acknowledge_errors, '_clears')
        self.title = ''
        self.append(Row(f'### {self.name}', HSpacer(), self.btns, sizing_mode='stretch_width', align=('end', 'start')))
        self.append(self.terminal)
        self.param['objects'].constant = True
        self.collapsed = True

    def _clone_params(self, overrides):
        params = super()._clone_params(overrides)
        del params['objects']
        return params

    def _attach_handler(self):
        for name in self.logger_names:
            logging.getLogger(name).addHandler(self.stream_handler)
            self._attached.add(name)

    def _detach_handler(self):
        for name in self._attached:
            logging.getLogger(name).removeHandler(self.stream_handler)
        self._attached.clear()

    def _change_loggers(self, event):
        if self._attached:
            self._detach_handler()
            self._attach_handler()

    @param.depends('formatter_args', 'only_last', watch=True)
    def _update_formatter(self):
        self.stream_handler.setFormatter(TermFormatter(**self.formatter_args, only_last=self.only_last))

    def _get_model(self, doc, root=None, parent=None, comm=None):
        self._attach_handler()
        return super()._get_model(doc, root, parent, comm)

    def _cleanup(self, root=None):
        super()._cleanup(root)
        if not self._models:
            self._detach_handler()

    def update_log_counts(self, *events):
        title = []
        if self._number_of_errors:
            title.append(f'<span style="color:rgb(190,0,0);">errors: </span>{self._number_of_errors}')
        if self._number_of_warnings:
            title.append(f'<span style="color:rgb(190,160,20);">w: </span>{self._number_of_warnings}')
        if self._number_of_infos:
            title.append(f'i: {self._number_of_infos}')

        self.title = ', '.join(title)

    def acknowledge_errors(self, event):
        self.param.update(_number_of_errors=0, _number_of_warnings=0, _number_of_infos=0)

    @param.depends("level", watch=True)
    def _update_level(self):
        self.stream_handler.setLevel(self.level)
