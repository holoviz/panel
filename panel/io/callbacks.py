"""
Defines callbacks to be executed on a thread or by scheduling it
on a running bokeh server.
"""
import asyncio
import inspect
import logging
import threading
import time
import uuid

from contextvars import Context
from functools import partial

import param

from ..util import function_name
from .logging import LOG_PERIODIC_END, LOG_PERIODIC_START
from .state import curdoc_locked, set_curdoc, state

log = logging.getLogger('panel.callbacks')
_periodic_logger = logging.getLogger(f'{__name__}.PeriodicCallback')

class PeriodicCallback(param.Parameterized):
    """
    Periodic encapsulates a periodic callback which will run both
    in tornado based notebook environments and on bokeh server. By
    default the callback will run until the stop method is called,
    but count and timeout values can be set to limit the number of
    executions or the maximum length of time for which the callback
    will run. The callback may also be started and stopped by setting
    the running parameter to True or False respectively.
    """

    callback = param.Callable(allow_refs=False, doc="""
        The callback to execute periodically.""")

    counter = param.Integer(default=0, doc="""
        Counts the number of executions.""")

    count = param.Integer(default=None, doc="""
        Number of times the callback will be executed, by default
        this is unlimited.""")

    log = param.Boolean(default=True, doc="""
        Whether the periodic callback should log its actions.""")

    period = param.Integer(default=500, doc="""
        Period in milliseconds at which the callback is executed.""")

    running = param.Boolean(default=False, doc="""
        Toggles whether the periodic callback is currently running.""")

    session_scoped = param.Boolean(default=True, doc="""
        If scheduled from inside a user session scopes the callback
        to that session.""")

    timeout = param.Integer(default=None, doc="""
        Timeout in milliseconds from the start time at which the callback
        expires.""")

    def __init__(self, **params):
        self._background = params.pop('background', False)
        super().__init__(**params)
        self._start_time = None
        self._cb = None
        self._updating = False
        self._doc = None
        # Serialises start, stop and counting runs, since threaded runs
        # of one callback may overlap
        self._lock = threading.RLock()

    @param.depends('running', watch=True)
    def _start(self):
        if not self.running or self._updating:
            return
        self.start()

    @param.depends('running', watch=True)
    def _stop(self):
        if self.running or self._updating:
            return
        self.stop()

    @param.depends('period', watch=True)
    def _update_period(self):
        if self._cb:
            # stop() zeroes the counter and start() re-stamps the start time,
            # so both are carried across the restart.
            counter, start_time = self.counter, self._start_time
            self.stop()
            self.start()
            with param.discard_events(self):
                self.counter = counter
            self._start_time = start_time

    def _begin_callback(self):
        doc = self._doc
        counter = self.counter
        if self.running:
            self.counter += 1
            counter = self.counter
            if self.count is not None and self.counter > self.count:
                self.stop()
        if not self.running:
            return None, None
        if doc and self.log:
            _periodic_logger.info(
                LOG_PERIODIC_START, id(doc), function_name(self.callback), counter
            )
            return counter, doc
        return counter, None

    def _exec_callback(self, post=False, busy_event_id=None):
        counter = log_doc = None
        try:
            with set_curdoc(self._doc):
                with self._lock:
                    counter, log_doc = self._begin_callback()
                cb = self.callback() if counter is not None else None
        finally:
            if post:
                self._post_callback(busy_event_id, counter=counter, doc=log_doc)
        return cb

    def _post_callback(self, busy_event_id=None, counter=None, doc=None):
        if doc and self.log:
            _periodic_logger.info(
                LOG_PERIODIC_END,
                id(doc),
                function_name(self.callback),
                self.counter if counter is None else counter,
            )
        if not self._background and busy_event_id is not None:
            state._remove_busy_event(busy_event_id)
        if self.timeout is not None:
            dt = (time.time() - self._start_time) * 1000
            if dt > self.timeout:
                self.stop()
        if self.counter == self.count:
            self.stop()

    async def _periodic_callback(self):
        busy_event_id = None
        if not self._background:
            busy_event_id = f'periodic-{uuid.uuid4().hex}'
            state._add_busy_event(busy_event_id)
        is_async = (
            inspect.isasyncgenfunction(self.callback) or
            inspect.iscoroutinefunction(self.callback)
        )
        if state._thread_pool and not is_async:
            try:
                future = state._thread_pool.submit(self._exec_callback, True, busy_event_id)
            except Exception:
                if busy_event_id is not None:
                    state._remove_busy_event(busy_event_id)
                raise
            future.add_done_callback(partial(state._handle_future_exception, doc=self._doc))
            return
        counter = log_doc = None
        try:
            with set_curdoc(self._doc):
                counter, log_doc = self._begin_callback()
                cb = self.callback() if counter is not None else None
            if inspect.isawaitable(cb):
                if self._doc:
                    with set_curdoc(self._doc):
                        await cb
                else:
                    await cb
        finally:
            self._post_callback(busy_event_id, counter=counter, doc=log_doc)

    async def _async_repeat(self, func):
        """
        Run func every interval seconds.

        If func has not finished before *interval*, will run again
        immediately when the previous iteration finished.
        """
        while True:
            start = time.monotonic()
            await func()
            timeout = (self.period/1000.) - (time.monotonic()-start)
            # sleep(0) still yields, so an overrunning callback runs again
            # immediately without holding the loop for the next iteration.
            await asyncio.sleep(max(timeout, 0))

    def _cleanup(self, session_context):
        self.stop()

    def start(self):
        """
        Starts running the periodic callback.
        """
        with self._lock:
            self._start_callback()

    def _start_callback(self):
        if self._cb is not None:
            raise RuntimeError('Periodic callback has already started.')
        if not self.running:
            try:
                self._updating = True
                self.running = True
            finally:
                self._updating = False
        self._start_time = time.time()
        if state.curdoc and state.curdoc.session_context and not state._is_pyodide and self.session_scoped:
            self._doc = state.curdoc
            # Bokeh schedules periodic callbacks in a threadsafe manner so we
            # can register directly even when initialization runs on a worker
            # thread rather than the server event loop thread.
            self._cb = self._doc.add_periodic_callback(self._periodic_callback, self.period)
        elif not state._on_loop_thread:
            # Bokeh may run locked document callbacks on an executor thread
            loop = state._document_loop(state.curdoc)
            getattr(loop, 'asyncio_loop', loop).call_soon_threadsafe(self.start)
        else:
            try:
                loop = asyncio.get_running_loop()
            except RuntimeError:
                loop = None
            if loop and loop.is_running():
                # A callback that is not session scoped must not keep the
                # context, and therefore the curdoc, of whoever started it.
                self._cb = loop.create_task(
                    self._async_repeat(self._periodic_callback),
                    context=None if self.session_scoped else Context()
                )

    def stop(self):
        """
        Stops running the periodic callback.
        """
        with self._lock:
            self._stop_callback()

    def _stop_callback(self):
        if self.running:
            try:
                self._updating = True
                self.running = False
            finally:
                self._updating = False
        with param.discard_events(self):
            self.counter = 0
        self._timeout = None
        if self._doc and self._cb and not state._is_pyodide:
            if self._doc._session_context:
                self._doc.callbacks.remove_session_callback(self._cb)
            elif self._cb in self._doc.callbacks.session_callbacks:
                self._doc.callbacks._session_callbacks.remove(self._cb)
        elif self._cb:
            self._cb.cancel()
        self._cb = None
        doc = self._doc or curdoc_locked()
        if doc and self.session_scoped:
            # Discarded in place, since rebuilding the set could drop a
            # callback another thread registers meanwhile
            doc.callbacks._session_destroyed_callbacks.discard(self._cleanup)
            self._doc = None
