from __future__ import annotations

import asyncio
import sys
import typing as t

from weakref import WeakSet

from panel.io.state import state
from panel.pane.base import Pane
from panel.viewable import Viewable

from .terminal import Terminal

if t.TYPE_CHECKING:
    from bokeh.document import Document


class Textual(Pane):
    """Run a Textual App on the Panel event loop and display it in a Terminal.

    Install textual and create a fresh App for each session.
    """

    priority = 1.0
    _updates = True

    @classmethod
    def applies(cls, object):
        if 'textual' not in sys.modules:
            return False
        from textual.app import App
        return isinstance(object, App)

    def __init__(self, object=None, **params):
        super().__init__(object=object, **params)
        self._running_app = None
        self._sessions: WeakSet[Document] = WeakSet()
        self._terminal = Terminal(**{
            p: getattr(self, p) for p in Viewable.param if p != 'name'
        })
        self._internal_callbacks.append(self.param.watch(self._link_terminal_params, list(Viewable.param)))
        self._terminal.param.watch(self._init_app, ['visible', 'nrows', 'ncols'])

    def _link_terminal_params(self, *events):
        self._terminal.param.update({event.name: event.new for event in events})

    def _init_app(self, *events):
        if self._running_app is not None:
            if self._running_app is not self.object:
                self._running_app.exit()
            return
        if not self.visible or not self._models or self.object is None or self.object.is_running or self.object._exit:
            return
        if self._terminal.ncols and self._terminal.nrows:
            self._running_app = self.object
            state.execute(self._run_app)

    async def _run_app(self):
        from ._textual import PanelDriver

        app = self._running_app
        if app is None:
            return
        app.driver_class = PanelDriver
        app.__panel__ = self
        # Textual normally captures process-wide stdout and stderr. Leave
        # the server's streams and the event loop's task factory in place.
        app._capture_stdout, app._capture_stderr = sys.stdout, sys.stderr
        loop = asyncio.get_running_loop()
        factory = loop.get_task_factory()
        # A concurrent startup may already have scheduled the restore.
        if factory is not asyncio.eager_task_factory:
            loop.call_soon(loop.set_task_factory, factory)
        try:
            await app.run_async(size=(self._terminal.ncols, self._terminal.nrows))
        finally:
            self._running_app = None
            if app is not self.object:
                self._terminal.clear()
                self._init_app()

    def _get_model(self, doc, root=None, parent=None, comm=None):
        model = self._terminal._get_model(doc, root, parent, comm)
        self._models[(root or model).ref['id']] = (model, parent)
        # App.exit() is permanent, but a layout may remount this pane.
        if comm is None and doc.session_context and doc not in self._sessions:
            self._sessions.add(doc)
            doc.on_session_destroyed(self._session_destroyed)
        self._init_app()
        return model

    def _session_destroyed(self, session_context):
        self._sessions.discard(session_context.document)
        if not self._sessions and self._running_app is not None:
            self._running_app.exit()

    def _update_pane(self, *events):
        if not self._models:
            self._init_app()
        super()._update_pane(*events)

    def _update_object(self, ref, doc, root, parent, comm):
        self._init_app()

    def _cleanup(self, root=None):
        self._terminal._cleanup(root)
        super()._cleanup(root)
        if not self._sessions and not self._models and self._running_app is not None:
            self._running_app.exit()
