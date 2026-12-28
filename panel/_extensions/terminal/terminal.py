from __future__ import annotations

import sys

from pathlib import Path
from threading import RLock

import param

from panel.config import config
from panel.custom import _BundledJSComponent
from panel.io.document import _HOLD_POLICY
from panel.io.model import apply_changes_without_dispatch
from panel.io.resources import DIST_DIR
from panel.util import edit_readonly
from panel.widgets.base import Widget

from ._subprocess import TerminalSubprocess

XTERM_VERSION = '6.0.0'


class Terminal(_BundledJSComponent, Widget):
    """Display text and ANSI escape sequences and receive input from xterm.js.

    Use as a file-like stream with `print(..., file=terminal)` or a logging
    handler. A terminal does not run a command unless Python calls
    `terminal.subprocess.run(...)`.
    """

    clear = param.Action(constant=True, doc="""
        Clear the screen, scrollback and output history.""")

    name = param.String(default='', constant=False, doc="""
        Alias for label.""")

    ncols = param.Integer(readonly=True, doc="""
        Number of columns after fitting the terminal to the available space.""")

    nrows = param.Integer(readonly=True, doc="""
        Number of rows after fitting the terminal to the available space.""")

    options = param.Dict(default={}, doc="""
        Options for the xterm.js constructor, such as fontSize and theme.""")

    output = param.String(default="", doc="""
        Text written since the last clear, including ANSI escape sequences.""")

    value = param.String(default="", label="Input", readonly=True, doc="""
        Input from the terminal, reset after each keystroke or paste.""")

    write_to_console = param.Boolean(default=False, doc="""
        Also write new output to the server's original standard output.""")

    _chunk = param.String(default='')

    _clears = param.Integer(default=0)

    # The clear counter pairs a reset with its patch even under hold('combine').
    _output = param.Tuple(default=(0, 0, False, ''))

    _ready = param.Boolean(default=False)

    _bundle = DIST_DIR / 'terminal.bundle.js'
    _esm = Path(__file__).with_suffix('.js')
    _esm_css = '@xterm/xterm/css/xterm.css'
    _importmap = {"imports": {
        "@xterm/xterm": f"https://esm.sh/@xterm/xterm@{XTERM_VERSION}",
        "@xterm/addon-fit": "https://esm.sh/@xterm/addon-fit@0.11.0",
        "@xterm/addon-web-links": "https://esm.sh/@xterm/addon-web-links@0.12.0",
    }}
    _rename = {
        'clear': None, 'label': None, 'value': None, 'write_to_console': None,
        'output': 'history', '_chunk': 'output',
    }
    _linked_properties = ('ncols', 'nrows', '_clears')

    def __init__(self, output=None, **params):
        params.update(clear=self._clear)
        super().__init__(output=output or "", **params)
        # Negative class precedence would also omit these from the JS data model.
        for name in ('options', '_chunk', '_clears', '_output', '_ready'):
            self.param[name].precedence = -1
        self._output_lock = RLock()
        self._appending = None
        self._output_generation = 0
        self._subprocess = None
        self._processes: set[TerminalSubprocess] = set()

    def __getstate__(self):
        state = super().__getstate__()
        del state['_output_lock']
        state['_subprocess'] = None
        state['_processes'] = set()
        return state

    def __setstate__(self, state):
        self._output_lock = RLock()
        super().__setstate__(state)

    def _get_properties(self, doc):
        generation = self._output_generation
        props = super()._get_properties(doc)
        data = props["data"]
        data._output_generation = generation
        data._output = (0, self._clears, False, '')
        data.history = props.pop('history', '')
        props['_data_aliases'] = ['ncols', 'nrows', 'options', 'output', 'history', '_clears']
        if not self._bundle_path:
            props['css_bundle'] = f'@import url("{config.npm_cdn}/@xterm/xterm@{XTERM_VERSION}/css/xterm.css");'
        return props

    def _cleanup(self, root=None):
        super()._cleanup(root)
        if not self._models:
            for process in self._processes.copy():
                process._stop()

    def _handle_msg(self, msg):
        if not isinstance(msg, dict) or not isinstance(msg.get("key"), str):
            return
        for process in self._processes.copy():
            process._send_input(msg['key'])
        with edit_readonly(self):
            try:
                self.value = msg["key"]
            finally:
                with param.discard_events(self):
                    self.value = ""

    def write(self, __s):
        """Append text or UTF-8 bytes and return the total history length."""
        text = __s.decode() if isinstance(__s, bytes) else str(__s)
        with self._output_lock:
            self._appending = self.output + text
            try:
                self.output = self._appending
            finally:
                self._appending = None
            length = len(self.output)
        if self.write_to_console and sys.__stdout__ is not None:
            sys.__stdout__.write(text)
        return length

    def _param_change(self, *events):
        # Mark replacements before Panel queues updates on each document loop.
        if any(event.name == 'output' and event.new is not self._appending for event in events):
            self._output_generation += 1
        super()._param_change(*events)

    def _update_model(self, events, msg, root, model, doc, comm):
        if 'history' in msg:
            msg.pop('history')
            data = model.data
            generation = self._output_generation
            output = self.output
            seq, clears, replace, pending = data._output
            # Loading modules and detached tabs may only receive the last patch.
            if not data._ready or model.document is None or data._output_generation != generation:
                replace, chunk = True, output
            else:
                chunk = output[len(data.history):]
                if self._has_held_output(model):
                    chunk = pending + chunk
                else:
                    replace = False
            # Keep snapshots current without sending the transcript on each write.
            patch = (seq + 1, self._clears, replace, chunk)
            snapshot = {'history': output}
            if not output and clears != self._clears == data._clears:
                # Echoing a browser clear would erase subsequent local writes.
                snapshot['_output'] = patch
            else:
                msg['_output'] = patch
            apply_changes_without_dispatch(doc, data, snapshot)
            data._output_generation = generation
        super()._update_model(events, msg, root, model, doc, comm)

    def _has_held_output(self, model=None):
        if model is None:
            return any(self._has_held_output(m) for m, _ in self._models.copy().values())
        doc = model.document
        return bool(doc and _HOLD_POLICY.get(doc, doc.callbacks.hold_value) == 'combine' and any(
            getattr(event, "model", None) is model.data and getattr(event, "attr", None) == "_output"
            for event in doc.callbacks._held_events
        ))

    def _clear(self, *events):
        with self._output_lock:
            self._clears += 1

    @param.depends('_clears', watch=True)
    def _reset_output(self):
        if self.output:
            self.output = ''
        else:
            # The browser can have local state even when the transcript is empty.
            self.param.trigger('output')

    def __repr__(self, depth=None):
        return f"Terminal(id={id(self)})"

    @property
    def subprocess(self):
        """Opt-in controller for a command chosen by the server application."""
        if self._subprocess is None:
            self._subprocess = TerminalSubprocess(self)
        return self._subprocess

    # File API

    @property
    def closed(self):
        return False

    def fileno(self):
        return -1

    def flush(self):
        pass

    def getvalue(self):
        return self.output

    def readable(self):
        return True

    def read(self, size=-1):
        if size == -1:
            return self.output
        return self.output[:size]

    def readlines(self, hint=-1):
        return self.output.split("\n")

    def seekable(self):
        return False

    def writable(self):
        return True

    def writelines(self, lines):
        for line in lines:
            self.write(line)
