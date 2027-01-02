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

from contextlib import contextmanager
from contextvars import Context
from functools import partial

import param

from ..util import cancel_task, function_name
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
        self._run = None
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
        with self._lock:
            if not self._cb:
                return
            counter, start_time = self.counter, self._start_time
            self.stop()
            self.start()
            with param.discard_events(self):
                self.counter = counter
            self._start_time = start_time

    @contextmanager
    def _callback_context(self, tick):
        with self._lock:
            run, callback, doc = tick or (self._run, self.callback, self._doc)
            active = run is self._run and self.running
            if active and self.count is not None and self.counter >= self.count:
                self.stop()
                active = False
            if active:
                self.counter += 1
                counter = self.counter
        if not active:
            yield None
            return

        log_callback = doc and self.log
        if log_callback:
            _periodic_logger.info(LOG_PERIODIC_START, id(doc), function_name(callback), counter)
        try:
            with set_curdoc(doc):
                yield callback
        finally:
            if log_callback:
                _periodic_logger.info(LOG_PERIODIC_END, id(doc), function_name(callback), counter)
            with self._lock:
                if run is self._run and (
                    (self.count is not None and self.counter >= self.count) or
                    (self.timeout is not None and (time.time() - self._start_time) * 1000 > self.timeout)
                ):
                    self.stop()

    def _exec_callback(self, tick=None):
        with self._callback_context(tick) as callback:
            if callback is not None:
                return callback()

    async def _periodic_callback(self, run=None, wait=False):
        with self._lock:
            if run is not None and run is not self._run:
                return
            callback, doc = self.callback, self._doc
            tick = self._run, callback, doc
        busy_event_id = None
        if not self._background:
            busy_event_id = f'periodic-{uuid.uuid4().hex}'
            state._add_busy_event(busy_event_id)
        is_async = inspect.isasyncgenfunction(callback) or inspect.iscoroutinefunction(callback)
        if state._thread_pool and not is_async:
            try:
                future = state._thread_pool.submit(self._exec_callback, tick)
            except Exception:
                if busy_event_id is not None:
                    state._remove_busy_event(busy_event_id)
                raise

            finished = None
            if wait:
                loop = asyncio.get_running_loop()
                finished = asyncio.Event()

            def done(future):
                try:
                    if busy_event_id is not None:
                        state._remove_busy_event(busy_event_id)
                    if not future.cancelled():
                        state._handle_future_exception(future, doc=doc)
                finally:
                    if finished is not None:
                        try:
                            loop.call_soon_threadsafe(finished.set)
                        except RuntimeError:
                            pass

            future.add_done_callback(done)
            if finished is not None:
                try:
                    await finished.wait()
                except asyncio.CancelledError:
                    future.cancel()
                    raise
            return
        try:
            with self._callback_context(tick) as callback:
                if callback is not None:
                    result = callback()
                    if inspect.isawaitable(result):
                        await result
        finally:
            if busy_event_id is not None:
                state._remove_busy_event(busy_event_id)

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
        if self._cb is not None or self._run is not None:
            raise RuntimeError('Periodic callback has already started.')
        if not self.running:
            try:
                self._updating = True
                self.running = True
            finally:
                self._updating = False
        self._start_time = time.time()
        run = object()
        if state.curdoc and state.curdoc.session_context and not state._is_pyodide and self.session_scoped:
            self._doc = state.curdoc
            # Bokeh schedules periodic callbacks in a threadsafe manner so we
            # can register directly even when initialization runs on a worker
            # thread rather than the server event loop thread.
            self._cb = self._doc.add_periodic_callback(partial(self._periodic_callback, run), self.period)
        elif not state._on_loop_thread:
            # Bokeh may run locked document callbacks on an executor thread
            loop = state._document_loop(state.curdoc)
            getattr(loop, 'asyncio_loop', loop).call_soon_threadsafe(self._start_on_loop, run)
        else:
            self._run = run
            self._start_on_loop(run)
            return
        # A failed registration must leave start() retryable.
        self._run = run

    def _start_on_loop(self, run):
        with self._lock:
            if run is not self._run:
                return
            try:
                loop = asyncio.get_running_loop()
            except RuntimeError:
                self._run = None
                return
            # Global callbacks must not retain the session that started them.
            self._cb = loop.create_task(
                self._async_repeat(partial(self._periodic_callback, run, wait=True)),
                context=None if self.session_scoped else Context()
            )

    def stop(self):
        """
        Stops running the periodic callback.
        """
        with self._lock:
            self._stop_callback()

    def _stop_callback(self):
        self._run = None
        if self.running:
            try:
                self._updating = True
                self.running = False
            finally:
                self._updating = False
        with param.discard_events(self):
            self.counter = 0
        if self._doc and self._cb and not state._is_pyodide:
            if self._doc._session_context:
                self._doc.callbacks.remove_session_callback(self._cb)
            elif self._cb in self._doc.callbacks.session_callbacks:
                self._doc.callbacks._session_callbacks.remove(self._cb)
        elif self._cb:
            cancel_task(self._cb)
        self._cb = None
        doc = self._doc or curdoc_locked()
        if doc and self.session_scoped:
            # Replacing the set could lose callbacks registered concurrently.
            doc.session_destroyed_callbacks.discard(self._cleanup)
            self._doc = None
