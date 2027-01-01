from __future__ import annotations

from threading import get_ident

from textual import constants
from textual._xterm_parser import XTermParser
from textual.driver import Driver
from textual.events import Resize
from textual.geometry import Size

# Timers can fire early on a coarse clock, e.g. by 16 ms on Windows, and the
# parser only gives up on an escape sequence after its full delay.
ESCAPE_TIMEOUT = getattr(constants, 'ESCAPE_DELAY', 0.1) + 0.05


class PanelDriver(Driver):
    """Bridge Textual's event parser and the terminal rendered in the browser."""

    def __init__(self, app, /, **kwargs):
        super().__init__(app, **kwargs)
        self._loop_thread = get_ident()
        self._terminal = app.__panel__._terminal
        self._input_watcher = self._size_watcher = self._tick = None

    def _resize(self, *events):
        size = Size(self._terminal.ncols, self._terminal.nrows)
        self.send_message(Resize(size, size))

    def _process_input(self, event):
        if get_ident() != self._loop_thread:
            self._loop.call_soon_threadsafe(self._process_input, event)
            return
        if self._input_watcher is None:
            return
        for message in self._parser.feed(event.new):
            self.process_message(message)
        # Escape by itself is only a key once the parser's timeout expires.
        if self._tick is not None:
            self._tick.cancel()
        if self._input_watcher is not None:
            self._tick = self._loop.call_later(ESCAPE_TIMEOUT, self._expire_input)

    def _expire_input(self):
        for message in self._parser.tick():
            self.process_message(message)

    def start_application_mode(self):
        self._parser = XTermParser(debug=self._debug)
        self._size_watcher = self._terminal.param.watch(self._resize, ['nrows', 'ncols'])
        self._input_watcher = self._terminal.param.watch(self._process_input, 'value')
        # Alternate screen, mouse tracking, hidden cursor and bracketed paste.
        self.write('\x1b[?1049h\x1b[?1000h\x1b[?1003h\x1b[?1015h\x1b[?1006h\x1b[?25l\x1b[?2004h')
        self._resize()

    def disable_input(self):
        if get_ident() != self._loop_thread:
            self._loop.call_soon_threadsafe(self.disable_input)
            return
        if self._tick is not None:
            self._tick.cancel()
            self._tick = None
        if self._input_watcher is not None:
            self._terminal.param.unwatch(self._input_watcher)
            self._input_watcher = None

    def stop_application_mode(self):
        self.disable_input()
        if self._size_watcher is not None:
            self._terminal.param.unwatch(self._size_watcher)
            self._size_watcher = None
            self.write('\x1b[?2004l\x1b[?1006l\x1b[?1015l\x1b[?1003l\x1b[?1000l\x1b[?1049l\x1b[?25h')

    def write(self, data: str) -> None:
        self._terminal.write(data)

    def flush(self):
        self._terminal.flush()

    def close(self):
        self.stop_application_mode()
