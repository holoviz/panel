"""
Various utilities for recording and embedding state in a rendered app.
"""
from __future__ import annotations

import asyncio
import datetime as dt
import inspect
import logging
import os
import shutil
import sys
import threading
import time
import typing as t

from collections import defaultdict
from collections.abc import (
    Callable, Coroutine, Hashable, Iterator, Iterator as TIterator,
    MutableMapping,
)
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager, nullcontext, suppress
from contextvars import Context, ContextVar
from dataclasses import dataclass, field
from functools import partial, wraps
from urllib.parse import urljoin
from weakref import WeakKeyDictionary, WeakSet

import param

from bokeh.document.locking import UnlockedDocumentProxy
from bokeh.io import curdoc as _curdoc
from pyviz_comms import CommManager as _CommManager

from ..util import decode_token, parse_timedelta
from ..util.warnings import deprecated
from .logging import LOG_SESSION_RENDERED, LOG_USER_MSG

_state_logger = logging.getLogger('panel.state')

if t.TYPE_CHECKING:
    from concurrent.futures import Future
    from types import ModuleType

    from bokeh.application.application import SessionContext
    from bokeh.document import Document
    from bokeh.model import Model
    from bokeh.models import ImportedStyleSheet, InlineStyleSheet
    from bokeh.server.contexts import ApplicationContext, BokehSessionContext
    from bokeh.server.session import ServerSession
    from IPython.display import DisplayHandle
    from param.parameterized import Event, Parameterized
    from pyviz_comms import Comm
    from tornado.ioloop import IOLoop

    from ..template.base import BaseTemplate
    from ..viewable import Renderable
    from ..widgets.indicators import BooleanIndicator
    from .application import TViewableFuncOrPath
    from .browser import BrowserInfo
    from .cache import _Stack
    from .callbacks import PeriodicCallback
    from .location import Location
    from .mcp import MCPApp
    from .notifications import NotificationAreaBase
    from .server import StoppableThread

    T = t.TypeVar("T")
    K = t.TypeVar('K', bound=Hashable)


@contextmanager
def set_curdoc(doc: Document | None):
    if doc:
        token = state._curdoc.set(doc)
    try:
        yield
    finally:
        if doc:
            # If _curdoc has been reset it will raise a ValueError
            with suppress(ValueError):
                state._curdoc.reset(token)

def curdoc_locked() -> Document | None:
    try:
        doc = _curdoc()
    except RuntimeError:
        return None
    if isinstance(doc, UnlockedDocumentProxy):
        doc = doc._doc
    return doc

def _invalidate_comm_misses(mutate):
    def wrapper(self, *args, **kwargs):
        result = mutate(self, *args, **kwargs)
        self.generation = object()
        return result
    return wrapper


class _ViewRegistry(dict):
    """A miss in the notebook comm lookup is valid only for one generation."""

    def __init__(self, *args, **kwargs):
        self.generation = object()
        self.update(*args, **kwargs)

    __setitem__ = _invalidate_comm_misses(dict.__setitem__)
    __delitem__ = _invalidate_comm_misses(dict.__delitem__)
    pop = _invalidate_comm_misses(dict.pop)
    popitem = _invalidate_comm_misses(dict.popitem)
    clear = _invalidate_comm_misses(dict.clear)
    setdefault = _invalidate_comm_misses(dict.setdefault)

    def update(self, *args, **kwargs):
        # Invalidate per insertion even if an iterator pauses or raises partway through.
        MutableMapping.update(self, *args, **kwargs)

    def __ior__(self, other):  # type: ignore[misc]
        self.update(other)
        return self


class _Undefined: pass


_tasks: set[asyncio.Task] = set()


def _run_in_new_context(fn, /, *args, **kwargs):
    # Submitted work belongs to no session unless it says so itself, e.g.
    # by setting the curdoc or by being an asyncio.to_thread call that
    # carries a copy of its caller's context.
    return Context().run(fn, *args, **kwargs)


@dataclass
class _ScheduledTask:
    callback: Callable[[], None]
    threaded: bool
    times: TIterator[float] | None = None
    # Queued timers must neither retain a cancelled task nor run its replacement.
    token: object = field(default_factory=object)


class _SharedThreadPoolExecutor(ThreadPoolExecutor):
    """
    Thread pool used both by Panel's ``state.execute(schedule='thread')`` and,
    when installed as an event loop's default executor, by Bokeh's
    ``asyncio.to_thread`` offloading. It is process-global and outlives
    individual event loops, so implicit shutdown driven by loop finalization
    (``run_until_complete`` / ``asyncio.run`` teardown calls
    ``shutdown_default_executor``) must not tear it down. Shutdown only happens
    explicitly via ``config._set_thread_pool`` / ``state.reset`` by passing
    ``_shared=False``.
    """

    def submit(self, fn, /, *args, **kwargs):
        # Workers are spawned lazily inside submit and, with
        # sys.flags.thread_inherit_context (the default on free-threaded
        # builds), keep a copy of the spawning context for their lifetime,
        # i.e. the curdoc of whichever session happened to spawn them.
        return Context().run(
            super().submit, _run_in_new_context, fn, *args, **kwargs
        )

    def shutdown(self, wait=True, *, cancel_futures=False, _shared=True):
        if _shared:
            # Ignore implicit shutdown from a loop that borrowed this pool.
            return None
        return super().shutdown(wait=wait, cancel_futures=cancel_futures)

Tat: t.TypeAlias = dt.datetime | Callable[[dt.datetime], dt.datetime] | TIterator[dt.datetime]

class _state(param.Parameterized):
    """
    Holds global state associated with running apps, allowing running
    apps to indicate their state to a user.
    """

    busy = param.Boolean(default=False, readonly=True, doc="""
       Whether the application is currently busy processing a user
       callback.""")

    cache = param.Dict(default={}, doc="""
       Global location you can use to cache large datasets or expensive computation results
       across multiple client sessions for a given server.""")

    encryption: t.Any = param.Parameter(default=None, doc="""
       Object with encrypt and decrypt methods to support encryption
       of secret variables including OAuth information.""")

    session_info = param.Dict(default={'total': 0, 'live': 0,
                                       'sessions': {}}, doc="""
       Tracks information and statistics about user sessions.""")

    webdriver: t.Any = param.Parameter(default=None, doc="""
      Browser used to export bokeh models to pngs: a Selenium WebDriver,
      or a Playwright Browser or BrowserContext.""")

    _base_url = param.String(default='/', readonly=True, doc="""
       Base URL for all server paths.""")

    _memoize_cache = param.Dict(default={}, doc="""
       A dictionary used by the cache decorator.""")

    _rel_path = param.String(default='', readonly=True, doc="""
       Relative path from the current app being served to the root URL.
       If application is embedded in a different server via autoload.js
       this will instead reflect an absolute path.""")

    # Holds temporary curdoc overrides per thread
    _curdoc: ContextVar[Document | None] = ContextVar('curdoc', default=None)

    # A token identifying the document lock acquisition the current
    # context runs under, matched against the token of the acquisition
    # each session is currently held by
    _document_lock: ContextVar[object | None] = ContextVar('document_lock', default=None)
    _document_lock_owners: t.ClassVar[WeakKeyDictionary[ServerSession, object]] = WeakKeyDictionary()

    # Whether to hold comm events
    _hold: bool = False

    # Used to ensure that events are not scheduled from the wrong thread
    _thread_id_: t.ClassVar[WeakKeyDictionary[Document, int]] = WeakKeyDictionary()
    _thread_pool = None

    # The event loops the thread pool was installed on as default executor
    _executor_loops: t.ClassVar[WeakSet[asyncio.AbstractEventLoop]] = WeakSet()

    # Admin application (remove in Panel 1.0 / Bokeh 3.0)
    _admin_context: ApplicationContext | None = None

    # Jupyter communication
    _comm_manager: type[_CommManager] = _CommManager
    _jupyter_kernel_context: BokehSessionContext | None = None
    _kernels: t.ClassVar[dict[str, tuple[t.Any, str, str, bool]]] = {}
    _ipykernels: t.ClassVar[WeakKeyDictionary[Document, t.Any]] = WeakKeyDictionary()

    # Locations
    _browser: t.ClassVar[BrowserInfo | None] = None # Global BrowserInfo, e.g. for notebook context
    _browsers: t.ClassVar[WeakKeyDictionary[Document, BrowserInfo]] = WeakKeyDictionary() # Server browser indexed by document

    # Locations
    _location: t.ClassVar[Location | None] = None # Global location, e.g. for notebook context
    _locations: t.ClassVar[WeakKeyDictionary[Document, Location]] = WeakKeyDictionary() # Server locations indexed by document

    # MCP Apps
    _mcp_apps: t.ClassVar[WeakKeyDictionary[Document, MCPApp]] = WeakKeyDictionary() # MCP App bridges indexed by document

    # Notifications
    _notification: t.ClassVar[NotificationAreaBase | None] = None # Global location, e.g. for notebook context
    _notifications: t.ClassVar[WeakKeyDictionary[Document, NotificationAreaBase]] = WeakKeyDictionary() # Server notifications indexed by document

    # Status code of the response serving a document, set by the app
    _response_status: t.ClassVar[WeakKeyDictionary[Document, int]] = WeakKeyDictionary()

    # Templates
    _template: t.ClassVar[BaseTemplate | None] = None
    _templates: t.ClassVar[WeakKeyDictionary[Document, BaseTemplate]] = WeakKeyDictionary() # Server templates indexed by document

    # An index of all currently active views
    _views: t.ClassVar[dict[str, tuple[Renderable, Model, Document, Comm | None]]] = _ViewRegistry()

    # For templates to keep reference to their main root
    _fake_roots: t.ClassVar[list[str]] = []

    # An index of all currently active servers
    _servers: t.ClassVar[dict[str, tuple[t.Any, TViewableFuncOrPath | dict[str, TViewableFuncOrPath], list[Document]]]] = {}
    _threads: t.ClassVar[dict[str, StoppableThread]] = {}
    _server_config: t.ClassVar[WeakKeyDictionary[t.Any, dict[str, t.Any]]] = WeakKeyDictionary()

    # Jupyter display handles
    _handles: t.ClassVar[dict[str, tuple[DisplayHandle, list[str]]]] = {}

    # Stacks for hashing
    _stacks: WeakKeyDictionary[threading.Thread, _Stack] = WeakKeyDictionary()

    # Dictionary of callbacks to be triggered on app load
    _onload: t.ClassVar[WeakKeyDictionary[Document, list[tuple[Callable[[], None | Coroutine[t.Any, t.Any, None]], bool]]]] = WeakKeyDictionary()
    _on_session_created: t.ClassVar[list[Callable[[SessionContext], None]]] = []
    _on_session_created_internal: t.ClassVar[list[Callable[[SessionContext], None]]] = []
    _on_session_destroyed: t.ClassVar[list[Callable[[SessionContext], None]]] = []
    _loaded: t.ClassVar[WeakKeyDictionary[Document, bool]] = WeakKeyDictionary()
    _connected: t.ClassVar[WeakKeyDictionary[Document, bool]] = WeakKeyDictionary()

    # Module that was run during setup and the callback that runs its
    # server lifecycle hooks once the server is started
    _setup_module: ModuleType | None = None
    _setup_file_callback: Callable[[], None] | None = None

    # Scheduled callbacks
    _scheduled: t.ClassVar[dict[str, _ScheduledTask]] = {}
    _scheduled_lock: t.ClassVar[threading.RLock] = threading.RLock()
    _periodic: t.ClassVar[WeakKeyDictionary[Document, list[PeriodicCallback]]] = WeakKeyDictionary()
    _change_callbacks: t.ClassVar[WeakKeyDictionary[Document, dict[str, Callable[[], Coroutine[t.Any, t.Any, None]]]]] = WeakKeyDictionary()

    # Indicators listening to the busy state
    _indicators: t.ClassVar[list[BooleanIndicator]] = []

    # Profilers
    _launching: t.ClassVar[set[Document]] = set()
    _profiles = param.Dict(default=defaultdict(list))

    # Endpoints
    _rest_endpoints: t.ClassVar[dict[str, tuple[list[Parameterized], list[str], Callable[[Event], t.Any]]]] = {}

    # Style cache
    _stylesheets: t.ClassVar[WeakKeyDictionary[Document, dict[str, ImportedStyleSheet]]] = WeakKeyDictionary()

    # Inlined copies of the CDN stylesheets on Documents rendered with
    # inline resources, keyed by the url they replace.
    _inline_stylesheets: t.ClassVar[WeakKeyDictionary[Document, dict[str, InlineStyleSheet]]] = WeakKeyDictionary()

    # Loading indicator CSS shared by all models on a Document, keyed by
    # the CSS text, so it is serialized once instead of inline per model.
    _loading_stylesheets: t.ClassVar[WeakKeyDictionary[Document, dict[str, InlineStyleSheet]]] = WeakKeyDictionary()

    # Loaded extensions
    _extensions_: t.ClassVar[WeakKeyDictionary[Document, list[str]]] = WeakKeyDictionary()

    # Locks
    _cache_locks: t.ClassVar[dict[str | tuple[t.Any, ...], threading.Lock]] = {'main': threading.Lock()}

    # The number of callers using each per-key lock in _cache_locks
    _cache_lock_users: t.ClassVar[dict[tuple[t.Any, ...], int]] = {}
    # Guards the creation of the per-Document singletons
    _document_locks: t.ClassVar[WeakKeyDictionary[Document, threading.RLock]] = WeakKeyDictionary()
    _singleton_lock: t.ClassVar[threading.RLock] = threading.RLock()

    _startup_locks: t.ClassVar[WeakKeyDictionary[Renderable, threading.RLock]] = WeakKeyDictionary()

    # Makes registering onload callbacks atomic with draining them
    _onload_lock: t.ClassVar[threading.RLock] = threading.RLock()
    _loading_docs: t.ClassVar[set[Document]] = set()

    # Sessions
    _sessions: t.ClassVar[dict[Hashable, ServerSession]] = {}
    _session_key_funcs: t.ClassVar[dict[str, Callable[[t.Any], t.Any]]] = {}

    # Layout editor
    _cell_outputs_default: t.ClassVar[defaultdict[Hashable, list[t.Any]]] = defaultdict(list)
    # Set by NotebookHandler for the notebook being run, so concurrent runs
    # each collect and render their own outputs.
    _cell_outputs_run: t.ClassVar[ContextVar[defaultdict[Hashable, list[t.Any]] | None]] = ContextVar('cell_outputs', default=None)
    _cell_layouts: t.ClassVar[defaultdict[Hashable, dict[str, dict]]] = defaultdict(dict)
    _session_outputs: t.ClassVar[WeakKeyDictionary[Document, dict[str, t.Any]]] = WeakKeyDictionary()

    # Override user info
    _oauth_user_overrides: t.ClassVar[dict[str, dict[str, t.Any]]] = {}
    # The IDs of the live sessions of each authenticated user
    _active_users: t.ClassVar[dict[str, set[str]]] = {}

    # Paths
    _rel_paths: t.ClassVar[WeakKeyDictionary[Document, str]] = WeakKeyDictionary()
    _base_urls: t.ClassVar[WeakKeyDictionary[Document, str]] = WeakKeyDictionary()

    # Watchers
    _watch_events: t.ClassVar[list[asyncio.Event]] = []
    _busy_cleanup_scheduled: t.ClassVar[PeriodicCallback | None] = None
    # Callbacks currently being processed as event_id -> started_at
    _busy_counter: t.ClassVar[dict[str, float]] = {}
    _busy_lock: t.ClassVar[threading.Lock] = threading.Lock()
    # Held by the one thread applying busy transitions. Busy watchers update
    # every session's indicators, so they must not run under _busy_lock.
    _busy_notify_lock: t.ClassVar[threading.Lock] = threading.Lock()
    # Held across read, assignment and watcher notification so concurrent
    # session events neither lose updates nor notify out of order; reentrant
    # since watchers run synchronously and may update session_info again
    _session_info_lock: t.ClassVar[threading.RLock] = threading.RLock()

    # Types
    _notification_type: t.ClassVar[type[NotificationAreaBase] | None] = None

    def __repr__(self) -> str:
        server_info = []
        for server, panel, _docs in self._servers.values():
            server_info.append(
                "{}:{:d} - {!r}".format(server.address or "localhost", server.port or 0, panel)
            )
        if not server_info:
            return "state(servers=[])"
        return "state(servers=[\n  {}\n])".format(",\n  ".join(server_info))

    def _document_loop(self, doc: Document | None) -> IOLoop | None:
        """
        Resolves the server event loop associated with a Document via its
        session context. Unlike ``IOLoop.current()`` this returns the loop
        the server is actually running on even when called from a worker
        thread (e.g. when Bokeh initializes a Document off the event
        loop).
        """
        if doc is None:
            return None
        session_context = getattr(doc, 'session_context', None)
        server_context = getattr(session_context, 'server_context', None)
        application_context = getattr(server_context, 'application_context', None)
        return getattr(application_context, 'io_loop', None)

    @property
    def _ioloop(self) -> IOLoop | asyncio.AbstractEventLoop:
        if state._is_pyodide:
            return asyncio.get_running_loop()
        loop = self._document_loop(self.curdoc)
        if loop is not None:
            return loop
        from tornado.ioloop import IOLoop
        return IOLoop.current()

    @property
    def _on_loop_thread(self) -> bool:
        """
        Whether the calling thread is the server event loop thread. Writes
        to Bokeh models and sockets are only safe on this thread.
        """
        if self._is_pyodide:
            return True
        loop = self._document_loop(self.curdoc)
        asyncio_loop = getattr(loop, 'asyncio_loop', loop)
        if asyncio_loop is None:
            # No server loop resolvable (e.g. notebook/pyodide/test contexts);
            # preserve legacy behaviour and treat as on-loop.
            return True
        try:
            return asyncio.get_running_loop() is asyncio_loop
        except RuntimeError:
            return False

    @property
    def _document_lock_held(self) -> bool:
        """
        Whether the calling thread is executing inside a locked Bokeh
        session callback even though it is not the server event loop
        thread itself. Bokeh dispatches such callbacks (e.g.
        next-tick callbacks) via `asyncio.to_thread`, so the callback
        body runs on a worker thread while the session's document lock
        is held for the duration. Mutating Bokeh models is safe in that
        case since no other code can be touching them concurrently, but
        raw socket writes are NOT (see `_on_loop_thread`).

        Only the context the lock was acquired for counts. Another
        callback holding the lock does not make writes from this
        thread safe, so ownership is tracked by `_own_document_lock`.
        """
        session = getattr(getattr(self.curdoc, 'session_context', None), 'session', None)
        owner = self._document_lock.get()
        return owner is not None and session is not None and self._document_lock_owners.get(session) is owner

    @contextmanager
    def _own_document_lock(self, session: ServerSession) -> Iterator[None]:
        """
        Marks the current context as running under the session's
        document lock. Must only be entered while the lock is held.
        """
        owner = object()
        previous = self._document_lock_owners.get(session)
        self._document_lock_owners[session] = owner
        token = self._document_lock.set(owner)
        try:
            yield
        finally:
            self._document_lock.reset(token)
            if self._document_lock_owners.get(session) is owner:
                if previous is None:
                    del self._document_lock_owners[session]
                else:
                    self._document_lock_owners[session] = previous

    def _install_thread_pool(self, loop: asyncio.AbstractEventLoop | None = None) -> None:
        """
        Installs the shared bounded thread pool (configured via
        ``config.nthreads`` / ``--num-threads``) as the default executor of
        the server event loop. This ensures work Bokeh offloads with
        ``asyncio.to_thread`` (locked callbacks and, for eligible apps,
        Document initialization) is bounded by the same pool as Panel's own
        ``state.execute(schedule='thread')`` rather than an unbounded one.
        """
        if self._thread_pool is None:
            return
        if loop is None:
            try:
                loop = asyncio.get_running_loop()
            except RuntimeError:
                return
        loop.set_default_executor(self._thread_pool)

    @property
    def _extensions(self):
        doc = self.curdoc
        if not (doc and doc in self._extensions_):
            return
        return self._extensions_[doc]

    @property
    def _current_thread(self) -> int | None:
        return threading.get_ident()

    @property
    def _is_launching(self) -> bool:
        curdoc = self.curdoc
        if not curdoc or not curdoc.session_context or not curdoc.session_context.server_context:
            return False
        return not bool(curdoc.session_context.server_context.sessions)

    @property
    def _is_server_session(self) -> bool:
        """
        Whether the current document belongs to a genuine served session,
        as opposed to a notebook comm-rendered document or the Jupyter
        extension's own render endpoint (both leave ``server_context``
        unset). Used to keep notebook-only resource defaults from leaking
        into a server started from within that same notebook process.
        """
        curdoc = self.curdoc
        return bool(
            curdoc and curdoc.session_context and curdoc.session_context.server_context
        )

    @property
    def _is_pyodide(self) -> bool:
        return '_pyodide' in sys.modules

    @property
    def _thread_id(self) -> int | None:
        if self._is_pyodide:
            return self._current_thread
        return self._thread_id_.get(self.curdoc) if self.curdoc else None

    @_thread_id.setter
    def _thread_id(self, thread_id: int) -> None:
        if self.curdoc:
            self._thread_id_[self.curdoc] = thread_id

    def _unblocked(self, doc: Document) -> bool:
        """
        Indicates whether Document events can be dispatched or have
        to scheduled on the event loop. Events can only be safely
        dispatched if:

        1. The Document to be modified is the same one that the server
           is currently processing.
        2. We are running on the server event loop thread (writing to
           Bokeh models and sockets is only safe there).
        3. The application has fully loaded and the Websocket is open.
        """
        return bool(
            doc is self.curdoc and
            (self._on_loop_thread or self._document_lock_held) and
            (not (doc and doc.session_context and getattr(doc.session_context, 'session', None))
             or self._connected.get(doc))
        )

    def _set_busy(self, busy: bool) -> None:
        # Flipping readonly on this one parameter is far cheaper than
        # edit_readonly(self), which toggles every parameter on state.
        pobj = self.param.busy
        pobj.readonly = pobj.constant = False
        try:
            self.busy = busy
        finally:
            pobj.readonly = pobj.constant = True

    def _add_busy_event(self, event_id: str) -> None:
        with self._busy_lock:
            self._busy_counter[event_id] = time.monotonic()
            cleanup = self._prepare_busy_cleanup()
        if cleanup is not None:
            # An eager task factory runs cleanup immediately, taking _busy_lock again.
            cleanup.start()
        self._sync_busy()

    def _remove_busy_event(self, event_id: str) -> None:
        self._cleanup_busy_counter(event_id)

    def _cleanup_busy_counter(self, event_id: str | None = None, timeout: float = 30.0) -> None:
        with self._busy_lock:
            counter = self._busy_counter
            if event_id is not None:
                counter.pop(event_id, None)
            if counter:
                expired = time.monotonic() - timeout
                for eid, started_at in list(counter.items()):
                    if started_at < expired:
                        del counter[eid]
        self._sync_busy()

    def _sync_busy(self) -> None:
        # A thread that finds another one notifying leaves its change to it,
        # which checks the counter again after releasing the lock, so the
        # last change is never lost.
        while bool(self._busy_counter) is not self.busy:
            if not self._busy_notify_lock.acquire(blocking=False):
                return
            try:
                while (busy := bool(self._busy_counter)) is not self.busy:
                    self._set_busy(busy)
            finally:
                self._busy_notify_lock.release()

    def _prepare_busy_cleanup(self) -> PeriodicCallback | None:
        if _state._busy_cleanup_scheduled:
            return None
        if self._on_loop_thread:
            try:
                asyncio.get_running_loop()
            except RuntimeError:
                # PeriodicCallback.start() would silently never run without a
                # running loop, so leave it unscheduled and retry on the next event.
                return None
        from .callbacks import PeriodicCallback
        _state._busy_cleanup_scheduled = PeriodicCallback(
            background=True,
            callback=self._cleanup_busy_counter,
            session_scoped=False,
            period=10000
        )
        return _state._busy_cleanup_scheduled

    @param.depends('busy', watch=True)
    def _update_busy(self) -> None:
        for indicator in list(self._indicators):
            docs = {model.document for model, _ in indicator._models.copy().values()}
            docs.discard(None)
            if not docs:
                self._sync_indicator(indicator)
            for doc in docs:
                # Other sessions' indicators are updated through their own
                # Document, i.e. on its event loop when it is not unblocked here.
                with set_curdoc(doc):
                    self.execute(partial(self._sync_indicator, indicator))

    def _sync_indicator(self, indicator: BooleanIndicator) -> None:
        indicator.value = self.busy

    def _init_session(self, event):
        if not self.curdoc.session_context:
            return
        from .server import logger
        session_id = self.curdoc.session_context.id
        with self._session_info_lock:
            info = self.session_info
            session = info['sessions'].get(session_id, {})
            if session.get('rendered') is not None:
                return
            logger.info(LOG_SESSION_RENDERED, id(self.curdoc))
            # Copy on write so watchers receive distinct old and new values;
            # only the changed session entry is copied to keep this cheap.
            self.session_info = {
                **info,
                'live': info['live'] + 1,
                'sessions': {
                    **info['sessions'],
                    session_id: {**session, 'rendered': dt.datetime.now().timestamp()}
                }
            }

    def _destroy_session(self, session_context):
        session_id = session_context.id
        with self._session_info_lock:
            info = self.session_info
            sessions = info['sessions']
            if session_id in sessions and sessions[session_id]['ended'] is None:
                session = sessions[session_id]
                self.session_info = {
                    **info,
                    'live': info['live'] - (session['rendered'] is not None),
                    'sessions': {
                        **sessions,
                        session_id: {**session, 'ended': dt.datetime.now().timestamp()}
                    }
                }
        doc = session_context._document

        if doc in self._periodic:
            for cb in self._periodic[doc]:
                try:
                    cb._cleanup(session_context)
                except Exception:
                    pass
            del self._periodic[doc]

        if doc in self._locations:
            loc = state._locations[doc]
            loc._server_destroy(session_context)
            del state._locations[doc]

        if doc in self._notifications:
            notification = self._notifications[doc]
            notification._server_destroy(session_context)
            del state._notifications[doc]

        if doc in self._mcp_apps:
            self._mcp_apps[doc]._server_destroy(session_context)
            del self._mcp_apps[doc]

        if doc in self._templates:
            del self._templates[doc]

        if doc in self._stylesheets:
            del self._stylesheets[doc]

        if doc in self._inline_stylesheets:
            del self._inline_stylesheets[doc]

        if doc in self._loading_stylesheets:
            del self._loading_stylesheets[doc]

    @property
    def _current_stack(self):
        current_thread = threading.current_thread()
        stack = self._stacks.get(current_thread, None)
        if stack is None:
            from .cache import _Stack
            stack = _Stack()
            self._stacks[current_thread] = stack
        return stack

    def _get_callback(self, endpoint: str):
        _updating: dict[int, bool] = {}
        def link(*events):
            event = events[0]
            obj = event.cls if event.obj is None else event.obj
            parameterizeds = self._rest_endpoints[endpoint][0]
            if obj not in parameterizeds:
                return
            updating = _updating.get(id(obj), [])
            values = {event.name: event.new for event in events
                      if event.name not in updating}
            if not values:
                return
            _updating[id(obj)] = list(values)
            for parameterized in parameterizeds:
                if id(parameterized) in _updating:
                    continue
                try:
                    parameterized.param.update(**values)
                except Exception:
                    raise
                finally:
                    if id(obj) in _updating:
                        not_updated = [p for p in _updating[id(obj)] if p not in values]
                        if not_updated:
                            _updating[id(obj)] = not_updated
                        else:
                            del _updating[id(obj)]
        return link

    def _startup_change_lock(self, doc: Document, component: Renderable) -> threading.RLock | nullcontext:
        # Only onload needs to wait for a worker between dequeueing a patch and updating Param.
        if self._loaded.get(doc) or (
            component is not self._browsers.get(doc) and component is not self._locations.get(doc)
        ):
            return nullcontext()
        return self._startup_locks.setdefault(component, threading.RLock())

    def _schedule_on_load(self, doc: Document, event) -> None:
        if self._thread_pool:
            future = self._thread_pool.submit(self._on_load, doc)
            future.add_done_callback(partial(self._handle_future_exception, doc=doc))
        else:
            self._on_load(doc)

    def _on_load(self, doc: Document | None = None) -> None:
        doc = doc or self.curdoc
        if not doc:
            return
        with self._onload_lock:
            if doc in self._loading_docs:
                return
            self._loading_docs.add(doc)
        try:
            self._load_document(doc)
        finally:
            with self._onload_lock:
                self._loading_docs.remove(doc)

    def _load_document(self, doc: Document) -> None:
        from ..config import config
        from .document import _dispatch_unconnected_events

        self._connected[doc] = True

        # Events held before the session connected which the full
        # Document serialization cannot reproduce are dispatched now
        # that there is a connection to write them to.
        _dispatch_unconnected_events(doc)

        # DocumentReady can arrive before the startup patches finish debouncing.
        for component in (self._browsers.get(doc), self._locations.get(doc)):
            if component is None:
                continue
            try:
                component._change_event(doc)
            except Exception as e:
                # _process_events already logged the error. Don't let a watcher stop onload.
                with set_curdoc(doc):
                    if handler := config.exception_handler:
                        handler(e)

        with self._onload_lock:
            if doc not in self._onload:
                self._loaded[doc] = True
                return

        from .profile import profile_ctx
        with set_curdoc(doc):
            if (doc and doc in self._launching) or not config.profiler:
                self._run_onload_callbacks(doc)
                return

            with profile_ctx(config.profiler) as sessions:
                self._run_onload_callbacks(doc)
            if doc.session_context:
                path = doc.session_context.request.path
                self._profiles[(path+':on_load', config.profiler)] += sessions
                self.param.trigger('_profiles')

    def _run_onload_callbacks(self, doc: Document) -> None:
        errors = []
        while True:
            # A late registration must either join the queue or see loaded=True.
            with self._onload_lock:
                callbacks = self._onload.pop(doc, None)
                if callbacks is None:
                    self._loaded[doc] = True
                    break
            for cb, threaded in callbacks:
                try:
                    self.execute(cb, schedule='thread' if threaded else False)
                except Exception as exc:
                    errors.append(exc)
        if len(errors) == 1:
            raise errors[0]
        if errors:
            raise ExceptionGroup('Errors in onload callbacks', errors)

    def _server_loop(self) -> IOLoop | None:
        """
        Returns the event loop of a running Panel server, if any.
        """
        for server, _, _ in list(self._servers.values()):
            io_loop = getattr(server, 'io_loop', None)
            asyncio_loop = getattr(io_loop, 'asyncio_loop', io_loop)
            if asyncio_loop is not None and asyncio_loop.is_running():
                return io_loop
        return None

    def _call_later(
        self, delay: float, callback: Callable[[], Coroutine[t.Any, t.Any, None]],
        context: Context | None = None
    ) -> None:
        """
        Schedules a coroutine function on the server event loop after a
        delay, as a task running in the given context (by default a copy
        of the caller's). May be called from a worker thread.
        """
        try:
            running = asyncio.get_running_loop()
        except RuntimeError:
            running = None
        loop = running if self._is_pyodide else self._document_loop(self.curdoc) or running
        if loop is None:
            from tornado.ioloop import IOLoop

            # A thread without an event loop of its own schedules on the
            # server, IOLoop.current() would create a loop nothing runs
            loop = IOLoop.current(instance=False) or self._server_loop()
            if loop is None:
                if threading.current_thread() is not threading.main_thread():
                    raise RuntimeError(
                        'Cannot schedule a callback from a thread without an '
                        'event loop while no Panel server is running.'
                    )
                loop = IOLoop.current()
        deadline = loop.time() + delay

        def _run() -> None:
            task = asyncio.get_running_loop().create_task(callback(), context=context)
            _tasks.add(task)
            task.add_done_callback(_tasks.discard)

        def _schedule() -> None:
            if running is not None and running is getattr(loop, 'asyncio_loop', loop):
                loop.call_at(deadline, _run)
            elif isinstance(loop, asyncio.AbstractEventLoop):
                loop.call_soon_threadsafe(loop.call_at, deadline, _run)
            else:
                loop.add_callback(loop.call_at, deadline, _run)

        # Both the timer and any cross-thread handoff capture the current context.
        if context is None:
            _schedule()
        else:
            context.copy().run(_schedule)

    async def _scheduled_cb(self, name: str, token: object) -> None:
        with self._scheduled_lock:
            task = self._scheduled.get(name)
            if task is None or task.token is not token or task.times is None:
                return
            times = task.times
        # A user-supplied iterator may wait on another thread scheduling work.
        try:
            at = next(times)
        except Exception:
            at = None
        with self._scheduled_lock:
            if self._scheduled.get(name) is not task:
                return
            if at is None or task.times is not times:
                del self._scheduled[name]
                at = None
        if at is not None:
            now = dt.datetime.now().timestamp()
            call_time_seconds = (at - now)
            # _scheduled_cb always runs on the server event loop, so reschedule
            # on the running loop rather than IOLoop.current(), which may point
            # at a different/stale loop in multi-server (e.g. ASGI) contexts.
            loop = asyncio.get_running_loop()

            def _reschedule():
                future = loop.create_task(self._scheduled_cb(name, token), context=Context())
                _tasks.add(future)
                future.add_done_callback(_tasks.discard)

            loop.call_later(call_time_seconds, _reschedule)
        try:
            self.execute(task.callback, schedule='thread' if task.threaded else 'auto')
        except Exception as e:
            self._handle_exception(e)

    def _handle_exception_wrapper(self, callback, doc: Document | None = None):
        @wraps(callback)
        def wrapper(*args, **kw):
            try:
                if doc:
                    with set_curdoc(doc):
                        return callback(*args, **kw)
                else:
                    return callback(*args, **kw)
            except Exception as e:
                self._handle_exception(e)
        return wrapper

    def _handle_future_exception(self, future: Future, doc: Document | None = None) -> None:
        exception = future.exception()
        if exception is None:
            return

        with set_curdoc(doc):
            self._handle_exception(exception)

    def _handle_exception(self, exception: BaseException) -> None:
        from ..config import config
        if config.exception_handler:
            config.exception_handler(exception)
        elif isinstance(exception, BaseException):
            raise exception
        else:
            self.log(f'Exception of unknown type raised: {exception}', level='error')

    def _register_session_destroyed(self, session_context: SessionContext):
        for cb in self._on_session_destroyed:
            session_context._document.on_session_destroyed(cb)

    #----------------------------------------------------------------
    # Public Methods
    #----------------------------------------------------------------

    def as_cached(self, key: str, fn: Callable[..., T], *args, ttl: int | None = None, **kwargs) -> T:
        """
        Caches the return value of a function globally across user sessions, memoizing on the given
        key and supplied positional and keyword arguments.

        Note: Positional and keyword arguments must be hashable.

        Pandas Example:

        >>> data = pn.state.as_cached('data', pd.read_csv, 'my_file.csv')
        >>> data = pn.state.as_cached('data', pd.read_csv, filepath_or_buffer=DATA_URL)

        Function Example:

        >>> def load_dataset(name):
        >>>     # some slow operation that uses name to load a dataset....
        >>>     return dataset
        >>> penguins = pn.state.as_cached('dataset-penguins', load_dataset, name='penguins')

        Parameters
        ----------
        key: (str)
          The key to cache the return value under.
        fn: (callable)
          The function or callable whose return value will be cached.
        *args: tuple
          Positional arguments to supply to the function.
        ttl: (int, keyword-only)
          The number of seconds to keep an item in the cache, or None
          if the cache should not expire. The default is None.
        **kwargs: dict
          Additional keyword arguments to supply to the function,
          which will be memoized over as well.

        Returns
        -------
        Returns the value returned by the cache or the value in
        the cache.
        """
        cache_key = (key, args, tuple(sorted(kwargs.items())))
        main = self._cache_locks['main']
        with main:
            lock = self._cache_locks.get(cache_key)
            if lock is None:
                self._cache_locks[cache_key] = lock = threading.Lock()
            users = self._cache_lock_users
            users[cache_key] = users.get(cache_key, 0) + 1
        try:
            with lock:
                if cache_key in self.cache:
                    ret, expiry = self.cache[cache_key]
                else:
                    ret, expiry = _Undefined, None
                if ret is _Undefined or (expiry is not None and expiry < time.monotonic()):
                    ret = fn(*args, **kwargs)
                    expiry = time.monotonic() + ttl if ttl else None
                    self.cache[cache_key] = (ret, expiry)
        finally:
            # Only the last user may drop the lock, otherwise a caller
            # waiting on it and a new caller would hold different locks.
            with main:
                if users[cache_key] > 1:
                    users[cache_key] -= 1
                else:
                    del users[cache_key], self._cache_locks[cache_key]
        return ret

    def add_periodic_callback(
        self, callback: Callable[[], None] | Coroutine[t.Any, t.Any, None],
        period: int = 500, count: int | None = None, timeout: int | None = None,
        start: bool = True
    ) -> PeriodicCallback:
        """
        Schedules a periodic callback to be run at an interval set by
        the period. Returns a PeriodicCallback object with the option
        to stop and start the callback.

        Parameters
        ----------
        callback: callable
          Callable function to be executed at periodic interval.
        period: int
          Interval in milliseconds at which callback will be executed.
        count: int
          Maximum number of times callback will be invoked.
        timeout: int
          Timeout in seconds when the callback should be stopped.
        start: boolean (default=True)
          Whether to start callback immediately.

        Returns
        -------
        Return a PeriodicCallback object with start and stop methods.
        """
        from .callbacks import PeriodicCallback
        cb = PeriodicCallback(
            callback=callback, period=period, count=count, timeout=timeout
        )
        if start:
            cb.start()
        if self.curdoc:
            self._periodic.setdefault(self.curdoc, []).append(cb)
        return cb

    def block_expiration(self):
        """
        Blocks expiration of the current session, if used as a context manager
        it will be unblocked afterwards.
        """
        session = self._current_session()
        if session is None:
            @contextmanager
            def noop():
                yield
            return noop()

        self._on_session_loop(session.block_expiration)

        @contextmanager
        def unblock():
            try:
                yield
            finally:
                self._on_session_loop(session.unblock_expiration)
        return unblock()

    def unblock_expiration(self):
        """
        Unblock the expiration of the current session.
        """
        session = self._current_session()
        if session is not None:
            self._on_session_loop(session.unblock_expiration)

    def _current_session(self) -> ServerSession | None:
        return getattr(getattr(self.curdoc, 'session_context', None), 'session', None)

    def _on_session_loop(self, callback: Callable[[], None]) -> None:
        # Bokeh only reads and updates the session's expiration counter
        # on its event loop, without a lock
        loop = self._document_loop(self.curdoc)
        if loop is None or self._on_loop_thread:
            callback()
        elif isinstance(loop, asyncio.AbstractEventLoop):
            loop.call_soon_threadsafe(callback)
        else:
            loop.add_callback(callback)

    def cancel_task(self, name: str, wait: bool=False):
        """
        Cancel a task scheduled using the `state.schedule_task` method by name.

        Parameters
        ----------
        name: str
            The name of the scheduled task.
        wait: boolean
            Whether to wait until after the next execution. If the task
            is still being set up, it is cancelled immediately.
        """
        key = f"{os.getpid()}_{name}"
        with self._scheduled_lock:
            task = self._scheduled.get(key)
            if task is None:
                raise KeyError(f'No task with the name {name!r} has been scheduled.')
            if wait and task.times is not None:
                # Keep the queued run but give it no further execution times.
                task.times = iter(())
            else:
                del self._scheduled[key]

    def clear_caches(self):
        """
        Clears caches generated by panel.io.cache function.
        """
        from .cache import _STORE_LOCKS, _STORES_LOCK, _drain_session_clears

        _drain_session_clears()
        disk_stores = []
        memory_stores = []
        with _STORES_LOCK:
            for key, cache in self._memoize_cache.items():
                stores = disk_stores if hasattr(cache, 'directory') else memory_stores
                stores.append((cache, _STORE_LOCKS.get(key)))
            self._memoize_cache.clear()
            _STORE_LOCKS.clear()

            # A replacement disk store would reopen the same directory.
            for cache, lock in disk_stores:
                with lock or nullcontext():
                    cache.clear()
                    cache.cache.close()
                    try:
                        shutil.rmtree(cache.directory)
                    except OSError:  # Windows wonkiness
                        pass
        for cache, lock in memory_stores:
            with lock or nullcontext():
                cache.clear()

    def _execute_on_thread(self, doc, callback):
        with set_curdoc(doc):
            if param.parameterized.iscoroutinefunction(callback):
                param.parameterized.async_executor(callback)
            else:
                self.execute(callback, schedule=False)

    def execute(
        self,
        callback: Callable[[], None | Coroutine[t.Any, t.Any, t.Any]],
        schedule: bool | t.Literal['auto', 'thread'] = 'auto'
    ) -> None:
        """
        Executes both synchronous and asynchronous callbacks
        appropriately depending on the context the application is
        running in. When running on the server callbacks are scheduled
        on the event loop ensuring the Bokeh Document lock is acquired
        and models can be modified directly.

        Parameters
        ----------
        callback: Callable[[], None]
          Callback to execute
        schedule: boolean | Literal['auto', 'thread']
          Whether to schedule the callback on the event loop, on a thread
          or execute them immediately.
        """
        doc = self.curdoc
        if schedule == 'thread':
            if not state._thread_pool:
                raise RuntimeError(
                    'Cannot execute callback on thread. Ensure you have '
                    'enabled threading setting `config.nthreads`.'
                )
            future = state._thread_pool.submit(partial(self._execute_on_thread, doc, callback))
            future.add_done_callback(self._handle_future_exception)
        elif param.parameterized.iscoroutinefunction(callback):
            param.parameterized.async_executor(callback)
        elif doc and doc.session_context and schedule == True:
            # Explicitly scheduled callbacks update models, so they are
            # batched into one locked callback writing a single message.
            from .document import schedule_model_update
            schedule_model_update(doc, callback)
        elif doc and doc.session_context and schedule == 'auto' and not self._unblocked(doc):
            doc.add_next_tick_callback(self._handle_exception_wrapper(callback, doc))
        else:
            try:
                callback()
            except Exception as e:
                state._handle_exception(e)

    def get_profile(self, profile: str):
        """
        Returns the requested profiling output.

        Parameters
        ----------
        profile: str
          The name of the profiling output to return.

        Returns
        -------
        Profiling output wrapped in a pane.
        """
        from .profile import get_profiles
        return get_profiles({(n, e): ps for (n, e), ps in state._profiles.items()
                             if n == profile})[0][1]

    def kill_all_servers(self) -> None:
        """
        Stop all servers and clear them from the current state.
        """
        # A server can register while another one is stopping.
        for server_id, entry in self._servers.copy().items():
            server, _, _ = entry
            thread = self._threads.get(server_id)
            if thread is not None:
                thread.stop()
            elif hasattr(server, 'should_exit'):
                # uvicorn.Server has no stop method, setting the exit flag is
                # the only way to shut it down from the outside.
                server.should_exit = True
            else:
                try:
                    server.stop()
                except AssertionError:  # can't stop a server twice
                    pass
            if self._servers.get(server_id) is entry:
                self._servers.pop(server_id, None)
            if thread is not None and self._threads.get(server_id) is thread:
                self._threads.pop(server_id, None)

    def log(self, msg: str, level: str = 'info') -> None:
        """
        Logs user messages to the Panel logger.

        Parameters
        ----------
        msg: str
          Log message
        level: str
          Log level as a string, i.e. 'debug', 'info', 'warning' or 'error'.
        """
        args: tuple[()] | tuple[int] = ()
        if self.curdoc:
            args = (id(self.curdoc),)
            msg = LOG_USER_MSG.format(msg=msg)
        getattr(_state_logger, level.lower())(msg, *args)

    def onload(self, callback: Callable[[], None | Coroutine[t.Any, t.Any, None]], threaded: bool = False):
        """
        Callback that is triggered when a session has been served.

        Parameters
        ----------
        callback: Callable[[], None] | Coroutine[Any, Any, None]
           Callback that is executed when the application is loaded
        threaded: bool
          Whether the onload callback can be threaded
        """
        doc = self.curdoc
        if doc is not None and not self._is_pyodide:
            with self._onload_lock:
                if not self.loaded:
                    self._onload.setdefault(doc, []).append((callback, threaded))
                    return
        if self._thread_pool:
            self.execute(callback, schedule='thread')
        else:
            self.execute(callback, schedule=False)

    def on_session_created(self, callback: Callable[[SessionContext], None]) -> None:
        """
        Callback that is triggered when a session is created.
        """
        if self.curdoc and self.curdoc.session_context:
            raise RuntimeError(
                "Cannot register session creation callback from within a session. "
                "If running a Panel application from the CLI set up the callback "
                "in a --setup script, if starting a server dynamically set it up "
                "before starting the server."
            )
        self._on_session_created.append(callback)

    def on_session_destroyed(self, callback: Callable[[SessionContext], None]) -> None:
        """
        Callback that is triggered when a session is destroyed.
        """
        doc = self.curdoc
        if doc:
            doc.on_session_destroyed(callback)
        else:
            if self._register_session_destroyed not in self._on_session_created:
                self._on_session_created.append(self._register_session_destroyed)
            self._on_session_destroyed.append(callback)

    def publish(
        self, endpoint: str, parameterized: param.Parameterized,
        parameters: list[str] | None = None
    ) -> None:
        """
        Publish parameters on a Parameterized object as a REST API.

        .. deprecated:: 1.10
            Will be removed in Panel 2.0 along with ``--rest-provider``.
            Declare custom endpoints in a ``--plugins`` module instead.

        Parameters
        ----------
        endpoint: str
          The endpoint at which to serve the REST API.
        parameterized: param.Parameterized
          The Parameterized object to publish parameters from.
        parameters: list(str) or None
          A subset of parameters on the Parameterized to publish.
        """
        deprecated(
            '2.0', 'pn.state.publish',
            extra=(
                "Declare custom endpoints in a --plugins module instead, see "
                "https://panel.holoviz.org/how_to/server/endpoints.html"
            )
        )
        if parameters is None:
            parameters = list(parameterized.param)
        if endpoint.startswith('/'):
            endpoint = endpoint[1:]
        if endpoint in self._rest_endpoints:
            parameterizeds, old_parameters, cb = self._rest_endpoints[endpoint]
            if set(parameters) != set(old_parameters):
                raise ValueError("Param REST API output parameters must match across sessions.")
            values = {k: v for k, v in parameterizeds[0].param.values().items() if k in parameters}
            parameterized.param.update(**values)
            parameterizeds.append(parameterized)
        else:
            cb = self._get_callback(endpoint)
            self._rest_endpoints[endpoint] = ([parameterized], parameters, cb)
        parameterized.param.watch(cb, parameters)

    def reset(self):
        """
        Resets the state object killing running servers and clearing
        any other state held by the server.
        """
        self.kill_all_servers()
        self._curdoc = ContextVar('curdoc', default=None)
        self._indicators.clear()
        self._location = None
        self._locations.clear()
        self._mcp_apps.clear()
        self._templates.clear()
        self._views.clear()
        self._connected.clear()
        self._loaded.clear()
        self.cache.clear()
        if _state._busy_cleanup_scheduled is not None:
            _state._busy_cleanup_scheduled.stop()
            _state._busy_cleanup_scheduled = None
        with self._busy_lock:
            self._busy_counter.clear()
        self._sync_busy()
        if self._thread_pool is not None:
            self._thread_pool.shutdown(wait=True, _shared=False)
            self._thread_pool = None
        self._sessions.clear()
        self._session_key_funcs.clear()
        self._on_session_created.clear()
        self._on_session_destroyed.clear()
        self._stylesheets.clear()
        self._inline_stylesheets.clear()
        self._loading_stylesheets.clear()
        with self._scheduled_lock:
            self._scheduled.clear()
        self._periodic.clear()
        self.session_info = {'total': 0, 'live': 0, 'sessions': {}}

    def schedule_task(
        self,
        name: str,
        callback: Callable[[], None],
        at: Tat | None = None,
        period: str | dt.timedelta | None = None,
        cron: str | None = None,
        threaded : bool = False
    ) -> None:
        """
        Schedules a task at a specific time or on a schedule.

        By default the starting time is immediate but may be
        overridden with the `at` keyword argument. The scheduling may
        be declared using the `period` argument or a cron expression
        (which requires the `croniter` library). Note that the `at`
        time should be in local time but if a callable is provided it
        must return a UTC time.

        Note that the scheduled callback must not be defined within a
        script served using `panel serve` because the script and all
        its contents are cleaned up when the user session is
        destroyed. Therefore the callback must be imported from a
        separate module or should be scheduled from a setup script
        (provided to `panel serve` using the `--setup` argument). Note
        also that scheduling is idempotent, i.e.  if a callback has
        already been scheduled under the same name subsequent calls
        will have no effect. This is ensured that even if you schedule
        a task from within your application code, the task is only
        scheduled once.

        A worker thread without an event loop schedules the task on a
        running Panel server. If no server is running, this raises
        `RuntimeError`.

        Parameters
        ----------
        name: str
          Name of the scheduled task
        callback: callable
          Callback to schedule
        at: datetime.datetime, Iterator or callable
          Declares a time to schedule the task at. May be given as a
          datetime or an Iterator of datetimes in the local timezone
          declaring when to execute the task. Alternatively may also
          declare a callable which is given the current UTC time and
          must return a datetime also in UTC.
        period: str or datetime.timedelta
          The period between executions, may be expressed as a
          timedelta or a string:

            - Week:   '1w'
            - Day:    '1d'
            - Hour:   '1h'
            - Minute: '1m'
            - Second: '1s'

        cron: str
          A cron expression (requires croniter to parse)
        threaded: bool
          Whether the callback should be run on a thread (requires
          config.nthreads to be set).
        """
        key = f"{os.getpid()}_{name}"
        # The name is claimed before the task is set up, so concurrent
        # calls, e.g. from the sessions of an app, schedule it once.
        claim = _ScheduledTask(callback, threaded)
        with self._scheduled_lock:
            existing = self._scheduled.setdefault(key, claim)
        if existing is not claim:
            if callback is not existing.callback:
                self.param.warning(
                    "A separate task was already scheduled under the "
                    f"name {name!r}. The new task will be ignored. If "
                    "you want to replace the existing task cancel it "
                    f"with `state.cancel_task({name!r})` before adding "
                    "a new task under the same name."
                )
            return
        try:
            if getattr(callback, '__module__', '').startswith('bokeh_app_'):
                raise RuntimeError(
                    "Cannot schedule a task from within the context of an "
                    "application. Either import the task callback from a "
                    "separate module or schedule the task from a setup "
                    "script that you provide to `panel serve` using the "
                    "--setup commandline argument."
                )
            if cron is None:
                if isinstance(period, str):
                    period_str, period = period, parse_timedelta(period)
                    if period is None:
                        raise ValueError(
                            f"Could not parse period {period_str!r}. Express it "
                            "as a number followed by a unit, e.g. '1w', '1d', "
                            "'1.5h', '30m', '1s', or pass a datetime.timedelta."
                        )
                if period is not None and period <= dt.timedelta(0):
                    raise ValueError(
                        f"The period of a scheduled task must be positive, got {period!r}."
                    )
                def dgen():
                    if isinstance(at, Iterator):
                        for new in at:
                            yield new.timestamp()
                        return
                    elif callable(at):
                        while True:
                            new = at(dt.datetime.now(dt.timezone.utc).replace(tzinfo=None))
                            if new is None:
                                return
                            yield new.replace(tzinfo=dt.timezone.utc).astimezone().timestamp()
                    elif period is None:
                        yield at.timestamp()
                        return
                    new_time = at or dt.datetime.now()
                    while True:
                        yield new_time.timestamp()
                        new_time += period
                diter = dgen()
            elif isinstance(at, Iterator) or callable(at):
                raise ValueError(
                    "When scheduling a task with croniter the at value must "
                    "be a concrete datetime value."
                )
            else:
                from croniter import croniter
                base = dt.datetime.now(dt.timezone.utc) if at is None else at
                diter = croniter(cron, base)
            now = dt.datetime.now().timestamp()
            try:
                call_time_seconds = (next(diter) - now)
            except StopIteration:
                call_time_seconds = None
            with self._scheduled_lock:
                if self._scheduled.get(key) is not claim:
                    # Cancelled while it was set up
                    return
                if call_time_seconds is None:
                    del self._scheduled[key]
                    return
                # A process-wide task must not inherit the scheduling session.
                self._call_later(
                    call_time_seconds, partial(self._scheduled_cb, key, claim.token), context=Context()
                )
                claim.times = diter
        except BaseException:
            with self._scheduled_lock:
                if self._scheduled.get(key) is claim:
                    del self._scheduled[key]
            raise

    def sync_busy(self, indicator: BooleanIndicator) -> None:
        """
        Syncs the busy state with an indicator with a boolean value
        parameter.

        Parameters
        ----------
        indicator: An BooleanIndicator to sync with the busy property
        """
        if not isinstance(indicator.param.value, param.Boolean):
            raise ValueError("Busy indicator must have a value parameter"
                             "of Boolean type.")
        with self._busy_lock:
            if indicator not in self._indicators:
                self._indicators.append(indicator)

    @property
    def _cell_outputs(self) -> defaultdict[Hashable, list[t.Any]]:
        outputs = self._cell_outputs_run.get()
        return self._cell_outputs_default if outputs is None else outputs

    #----------------------------------------------------------------
    # Public Properties
    #----------------------------------------------------------------

    def _decode_cookie(self, cookie_name, cookie=None):
        cookie = self.cookies.get(cookie_name)
        if cookie is None:
            return None
        cookie = self._decode_signed(cookie_name, cookie)
        return None if cookie is None else self._decrypt_cookie(cookie)

    def _decrypt_cookie(self, cookie):
        if self.encryption is None:
            return cookie.decode('utf-8')
        return self.encryption.decrypt(cookie).decode('utf-8')

    @property
    def access_token(self) -> str | None:
        """
        Returns the OAuth access_token if enabled.
        """
        user = self.user
        overrides = self._oauth_user_overrides.get(user) if user is not None else None
        if overrides and 'access_token' in overrides:
            return overrides['access_token']
        access_token = self._decode_cookie('access_token')
        if not access_token:
            return None
        try:
            decoded_token = decode_token(access_token)
        except Exception:
            return access_token
        if decoded_token['exp'] <= dt.datetime.now(dt.timezone.utc).timestamp():
            return None
        return access_token

    @property
    def app_url(self) -> str | None:
        """
        Returns the URL of the app that is currently being executed.
        """
        if not (self.curdoc and self.curdoc.session_context):
            return None
        session_context = self.curdoc.session_context
        request = session_context.request
        app_url = (
            getattr(request, 'app_path', None)
            if request is not None else None
        ) or session_context.server_context.application_context.url
        try:
            app_url = session_context.token_payload.get('app_path', app_url)
        except AssertionError:
            pass
        app_url = app_url[1:] if app_url.startswith('/') else app_url
        return urljoin(self.base_url, app_url)

    def _get_or_create(
        self, registry: WeakKeyDictionary[Document, T], doc: Document, factory: Callable[[], T]
    ) -> T:
        """
        Create the object once per document. The factory holds the document's
        initialization lock, so it must not wait for other session threads.
        """
        obj = registry.get(doc)
        if obj is not None:
            return obj
        lock = self._document_locks.get(doc) or self._document_locks.setdefault(doc, threading.RLock())
        with lock:
            obj = registry.get(doc)
            if obj is None:
                obj = registry[doc] = factory()
        return obj

    @property
    def browser_info(self) -> BrowserInfo | None:
        from ..config import config
        from .browser import BrowserInfo
        doc = self.curdoc
        if config.browser_info and doc and doc.session_context:
            browser = self._get_or_create(self._browsers, doc, BrowserInfo)
        elif doc is None:
            if self._browser is None and config.browser_info:
                with self._singleton_lock:
                    if self._browser is None:
                        _state._browser = BrowserInfo()
            browser = self._browser  # type: ignore
        else:
            browser = self._browsers.get(doc)  # type: ignore
        return browser

    @property
    def curdoc(self) -> Document | None:
        """
        Returns the Document that is currently being executed.
        """
        curdoc = self._curdoc.get()
        if curdoc:
            return curdoc
        try:
            doc = curdoc_locked()
            pyodide_session = self._is_pyodide and 'pyodide_kernel' not in sys.modules
            if doc and (doc.session_context or pyodide_session):
                return doc
        except Exception:
            return None
        return None

    @curdoc.setter
    def curdoc(self, doc: Document) -> None:
        """
        Overrides the current Document.
        """
        self._curdoc.set(doc)

    @property
    def cookies(self) -> dict[str, str]:
        """
        Returns the cookies associated with the request that started the session.
        """
        return self.curdoc.session_context.request.cookies if self.curdoc and self.curdoc.session_context else {}

    @property
    def headers(self) -> dict[str, str | list[str]]:
        """
        Returns the header associated with the request that started the session.
        """
        return self.curdoc.session_context.request.headers if self.curdoc and self.curdoc.session_context else {}

    @property
    def base_url(self) -> str:
        base_url = self._base_url
        if self.curdoc:
            return self._base_urls.get(self.curdoc, base_url)
        return base_url

    @base_url.setter
    def base_url(self, value: str):
        if self.curdoc:
            self._base_urls[self.curdoc] = value
        else:
            self._base_url = value

    def set_response_status(self, status: int) -> None:
        """
        Sets the HTTP status code of the response serving the page of the
        current session, e.g. 404 when the app shows a page that does not
        exist. The app is still rendered, so it can show its own page. It
        has no effect once the page was served.

        Parameters
        ----------
        status: int
          The HTTP status code, e.g. 404. The response carries the page,
          so it must be a status that allows a body, i.e. 200-599 other
          than 204, 205 and 304.
        """
        doc = self.curdoc
        if doc is None:
            raise RuntimeError("The response status can only be set while serving a session.")
        if not isinstance(status, int) or isinstance(status, bool) or not 100 <= status <= 599:
            raise ValueError(f"The response status must be an HTTP status code, not {status!r}.")
        if status < 200 or status in (204, 205, 304):
            raise ValueError(
                f"The response status {status} does not allow a body, so it cannot "
                "be used for the response serving the page."
            )
        self._response_status[doc] = status

    @property
    def rel_path(self) -> str | None:
        rel_path = self._rel_path
        if self.curdoc:
            return self._rel_paths.get(self.curdoc, rel_path)
        return rel_path

    @rel_path.setter
    def rel_path(self, value: str | None):
        if value is None:
            if self.curdoc:
                self._rel_paths.pop(self.curdoc, None)
            else:
                self._rel_path = ''
        elif self.curdoc:
            self._rel_paths[self.curdoc] = value
        else:
            self._rel_path = value

    @property
    def loaded(self) -> bool:
        """
        Whether the application has been fully loaded.
        """
        curdoc = self.curdoc
        if curdoc:
            if curdoc in self._loaded:
                return self._loaded[curdoc]
            elif curdoc.session_context:
                return False
        return True

    @property
    def location(self) -> Location | None:
        doc = self.curdoc
        if doc is None:
            return self._location

        def create() -> Location:
            from .location import Location
            if doc.session_context:
                return Location.from_request(doc.session_context.request)
            return Location()
        return self._get_or_create(self._locations, doc, create)

    @property
    def log_terminal(self):
        from .admin import log_terminal
        return log_terminal

    @staticmethod
    def _notification_js_events() -> dict[str, dict[str, t.Any]]:
        from panel.config import config
        js_events = {}
        if config.ready_notification:
            js_events['document_ready'] = {'type': 'success', 'message': config.ready_notification, 'duration': 3000}
        if config.disconnect_notification:
            js_events['connection_lost'] = {'type': 'error', 'message': config.disconnect_notification}
        return js_events

    @property
    def mcp(self) -> MCPApp | None:
        """
        The MCP Apps (SEP-1865) host connection of the current session.

        Only available when the session was requested as an MCP App View,
        i.e. served with ``panel serve --mcp`` or requested with the
        ``?mcp=1`` query parameter, and ``None`` otherwise.
        """
        curdoc = self.curdoc
        if curdoc is None or curdoc.session_context is None:
            return None
        if curdoc in self._mcp_apps:
            return self._mcp_apps[curdoc]
        if not self._mcp_requested(curdoc):
            return None
        from .mcp import MCPApp
        mcp = self._mcp_apps[curdoc] = MCPApp()
        return mcp

    @classmethod
    def _mcp_requested(cls, doc: Document) -> bool:
        request = doc.session_context.request if doc.session_context else None
        return cls._mcp_request(request)

    @staticmethod
    def _mcp_request(request: t.Any) -> bool:
        from ..config import config
        arguments = getattr(request, 'arguments', None)
        values = arguments.get('mcp') if arguments else None
        if not values:
            return bool(config.mcp)
        value = values[-1]
        if isinstance(value, bytes):
            value = value.decode('utf-8', errors='ignore')
        return value.strip().lower() not in ('0', 'false', 'no', 'off')

    @property
    def notifications(self) -> NotificationAreaBase | None:
        if self.curdoc is None:
            return self._notification

        doc = self.curdoc
        is_session = (doc.session_context is not None or self._is_pyodide)
        notifications = self._notifications.get(doc)
        if notifications is not None:
            return notifications

        from panel.config import config
        if not (config.notifications and is_session):
            return None if is_session else self._notification

        def create() -> NotificationAreaBase:
            return self._notification_area_type()(js_events=self._notification_js_events())
        return self._get_or_create(self._notifications, doc, create)

    def _notification_area_type(self) -> type[NotificationAreaBase]:
        """
        The notification area type for the current session, which is the one
        its design declares or otherwise the default.
        """
        from panel.config import config
        area_type = getattr(config.design, '_notification_area', None)
        if area_type is not None:
            return area_type
        if _state._notification_type is None:
            from panel.io.notifications import NotificationArea
            return NotificationArea
        return _state._notification_type

    def _resolve_notifications(self) -> NotificationAreaBase | None:
        """
        Returns the session's notification area, replacing it if it does not
        match the session's design. The area is often created before the
        design is selected, e.g. when the application configures it before
        creating any components, so this is resolved again at render time.
        """
        notifications = self.notifications
        if notifications is None or self.curdoc is None:
            return notifications
        area_type = self._notification_area_type()
        if isinstance(notifications, area_type):
            return notifications
        from panel.io.notifications import Notification, NotificationAreaBase
        params = {
            k: v for k, v in notifications.param.values().items()
            if k in NotificationAreaBase.param and k not in ('name', 'notifications')
        }
        resolved = area_type(**params)
        for notification in list(notifications.notifications):
            values = notification if isinstance(notification, dict) else notification.param.values()
            if values.get('_destroyed'):
                continue
            replacement = resolved.send(
                values.get('message', ''), values.get('duration', 3000),
                values.get('notification_type'), values.get('background'),
                values.get('icon')
            )
            if (
                isinstance(notification, Notification) and isinstance(replacement, Notification)
                and replacement is not notification
            ):
                notification._replace(replacement)
        self._notifications[self.curdoc] = resolved
        return resolved

    @property
    def refresh_token(self) -> str | None:
        """
        Returns the OAuth refresh_token if enabled and available.
        """
        user = self.user
        overrides = self._oauth_user_overrides.get(user) if user is not None else None
        if overrides and 'refresh_token' in overrides:
            return overrides['refresh_token']
        refresh_token = self._decode_cookie('refresh_token')
        if not refresh_token:
            return None
        try:
            decoded_token = decode_token(refresh_token)
        except ValueError:
            return refresh_token
        if decoded_token['exp'] <= dt.datetime.now(dt.timezone.utc).timestamp():
            return None
        return refresh_token

    @property
    def served(self):
        """
        Whether we are currently inside a script or notebook that is
        being served using `panel serve`.
        """
        if self._is_pyodide:
            # Converted apps run as __main__ but init_doc mocks a session
            from .document import MockSessionContext
            curdoc = self.curdoc
            if curdoc is not None and isinstance(curdoc.session_context, MockSessionContext):
                return True
        try:
            return inspect.stack()[1].frame.f_globals['__name__'].startswith('bokeh_app_')
        except Exception:
            return False

    @property
    def session_args(self) -> dict[str, list[bytes]]:
        """
        Returns the request arguments associated with the request that started the session.
        """
        return self.curdoc.session_context.request.arguments if self.curdoc and self.curdoc.session_context else {}

    @property
    def route_params(self) -> dict[str, str]:
        """
        Returns route parameters captured from wildcard routes.
        """
        if not (self.curdoc and self.curdoc.session_context):
            return {}
        request = self.curdoc.session_context.request
        if request is not None:
            route_params = getattr(request, 'route_params', None)
            if isinstance(route_params, dict):
                return {str(k): str(v) for k, v in route_params.items()}
        try:
            route_params = self.curdoc.session_context.token_payload.get('route_params', {})
        except AssertionError:
            return {}
        return dict(route_params) if isinstance(route_params, dict) else {}

    @property
    def template(self) -> BaseTemplate | None:
        from ..config import config
        doc = self.curdoc

        def create() -> BaseTemplate:
            template = config.template(theme=config.theme)  # type: ignore[operator]
            if not config.design:
                config.design = template.design
            return template

        if doc is not None:
            return self._get_or_create(self._templates, doc, create)
        if self._template is None:
            with self._singleton_lock:
                if self._template is None:
                    _state._template = create()
        return self._template

    def _decode_signed(self, name: str, value: str) -> bytes | None:
        from tornado.web import decode_signed_value

        from ..config import config
        if not config.cookie_secret:
            return None
        # Accept every cookie the auth provider accepts (it uses oauth_expiry)
        # without expiring sessions sooner than Tornado's 31 day default.
        max_age = max(31, config.oauth_expiry)
        return decode_signed_value(config.cookie_secret, name, value, max_age_days=max_age)

    def _signed_user(self, cookies: dict[str, str]) -> str | None:
        user = cookies.get('user')
        decoded = None if user is None else self._decode_signed('user', user)
        return None if decoded is None else decoded.decode('utf-8')

    def _is_guest(self, request: t.Any) -> bool:
        """
        Whether the request identifies a guest, which requires a guest
        cookie signed by the server, guest access to cover the request
        path and no authenticated user.
        """
        from ..auth import BasicAuthProvider
        from ..config import config
        cookies = request.cookies if request is not None else {}
        guest = cookies.get('is_guest')
        if not guest or self._signed_user(cookies) is not None:
            return False
        if not config.oauth_optional:
            path = (getattr(request, 'uri', None) or '').split('?', 1)[0]
            if not any(
                BasicAuthProvider._guest_endpoint_covers(gep, path)
                for gep in config.oauth_guest_endpoints or []
            ):
                return False
        return self._decode_signed('is_guest', guest) is not None

    @property
    def _session_request(self) -> t.Any:
        return self.curdoc.session_context.request if self.curdoc and self.curdoc.session_context else None

    @property
    def user(self) -> str | None:
        """
        Returns the OAuth user if enabled.
        """
        if self._is_guest(self._session_request):
            return "guest"
        return self._signed_user(self.cookies)

    @property
    def user_info(self) -> dict[str, t.Any] | None:
        """
        Returns the OAuth user information if enabled.
        """
        if self._is_guest(self._session_request):
            return {"user": "guest", "username": "guest"}
        id_token = self._decode_cookie('id_token')
        if id_token is None:
            return None
        return decode_token(id_token)

state = _state()
