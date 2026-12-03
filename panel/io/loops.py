"""
Session-owned event loops: serve one Panel/Bokeh server from several
Tornado IOLoops in one process (``panel serve --num-loops N``).

Every session is owned by exactly one loop for its whole lifetime. One
acceptor thread owns the listening sockets and routes each accepted
connection to a loop:

- a websocket upgrade carries the session token in
  ``Sec-WebSocket-Protocol: bokeh, <token>``; the session id in the token
  is looked up in the process-wide session registry and the connection is
  handed to the loop that owns the session;
- an HTTP request bound to a session (``Bokeh-Token``/``Bokeh-Session-Id``
  headers or ``bokeh-token``/``bokeh-session-id`` query args, e.g. Bokeh's
  ``embed.json``) is routed to the owner loop in the same way;
- any other request (page, static files, REST) goes to the least loaded
  loop (sessions plus recent page requests). A page request creates the
  session on that loop, which claims the session id in the registry before
  the page is returned.

Since routing happens per connection, every response except a websocket
upgrade carries ``Connection: close`` so a keep-alive connection cannot
carry a later session-bound request to the wrong loop.

The acceptor only peeks at the request head (``MSG_PEEK``) and then hands
the socket to the target loop's ``HTTPServer``, which serves it through
Tornado's normal connection handling.

Loop 0 is the loop of the main thread (``Server.io_loop``); it runs the
once-per-process work (admin context, setup and autoreload hooks, the
application ``on_server_loaded`` hooks). Each loop has its own
``BokehTornado`` and ``ApplicationContext`` per application.

Patches to Bokeh are marked ``BOKEH UPSTREAM``.
"""
from __future__ import annotations

import asyncio
import collections
import logging
import os
import selectors
import socket
import threading
import time
import typing as t

from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from urllib.parse import parse_qs

import bokeh.server.server as bk_server

from bokeh.server.contexts import ApplicationContext
from bokeh.util.token import get_session_id
from tornado.httpserver import HTTPServer
from tornado.ioloop import IOLoop
from tornado.web import OutputTransform

from .state import state

if t.TYPE_CHECKING:
    from bokeh.server.tornado import BokehTornado

log = logging.getLogger('panel.io.loops')

#: Largest request head the acceptor peeks at before giving up on parsing it.
MAX_HEAD_BYTES = 64 * 1024
#: How long a connection may take to send its request head before it is
#: handed to an arbitrary loop.
HEAD_TIMEOUT_S = 10.0
#: Listen backlog of the acceptor's sockets. Tornado binds with 128, but
#: every session opens a page and a websocket connection, so a burst of a
#: few hundred sessions overflows it and the dropped connections only retry
#: after 1 to 3 s. The kernel caps it at net.core.somaxconn.
LISTEN_BACKLOG = 2048
#: Threads in each loop's default executor (no --num-threads), where Bokeh
#: applies patches, serializes replies and runs locked next-tick callbacks.
#: Python's default of cpu_count + 4 per loop gives hundreds of threads that
#: mostly preempt each other.
LOOP_EXECUTOR_WORKERS = 4
#: Window in which routed page requests count towards a loop's load, so a
#: burst of new sessions is spread before the loops register them.
RECENT_ROUTE_WINDOW_S = 2.0

#: Print one line per routed websocket, session creation and discard, for
#: checking session ownership from the server log.
TRACE = bool(os.environ.get('PANEL_LOOPS_TRACE'))

_ASSET_SUFFIXES = (b'.js', b'.mjs', b'.css', b'.map', b'.png', b'.svg', b'.ico', b'.woff', b'.woff2', b'.ttf', b'.json')


def trace(msg: str, *args: t.Any) -> None:
    print('LOOPS ' + (msg % args), flush=True)  # noqa: T201


class LoopWorker:
    """One event loop thread with its own BokehTornado and HTTPServer."""

    def __init__(self, group: LoopGroup, index: int) -> None:
        self.group = group
        self.index = index
        self.io_loop: IOLoop | None = None
        self.tornado: BokehTornado | None = None
        self.http: HTTPServer | None = None
        self.thread: threading.Thread | None = None
        self.ready = threading.Event()
        self.sessions = 0
        self.sessions_created = 0
        self.ws_opened = 0
        self.connections = 0
        self.websockets_routed = 0
        self.recent_routes: collections.deque[float] = collections.deque()

    @property
    def thread_name(self) -> str:
        return self.thread.name if self.thread else threading.main_thread().name

    def attach(self, tornado: BokehTornado) -> None:
        self.tornado = tornado
        for context in tornado.applications.values():
            context._panel_loop_worker = self  # type: ignore[attr-defined]

    def load(self, now: float) -> int:
        recent = self.recent_routes
        while recent and now - recent[0] > RECENT_ROUTE_WINDOW_S:
            recent.popleft()
        return self.sessions + len(recent)

    def handle_connection(self, conn: socket.socket, address: t.Any) -> None:
        # Tornado's TCPServer._handle_connection wraps the socket in an
        # IOStream bound to IOLoop.current(), so it must run on this loop.
        assert self.http is not None
        self.http._handle_connection(conn, address)

    def _run(self) -> None:
        aloop = asyncio.new_event_loop()
        asyncio.set_event_loop(aloop)
        self.io_loop = IOLoop.current()
        assert self.tornado is not None
        self.tornado.initialize(self.io_loop)
        for context in self.tornado.applications.values():
            # Application lifecycle hooks run once per process, on loop 0.
            context.run_load_hook = _noop  # type: ignore[method-assign]
            context.run_unload_hook = _noop  # type: ignore[method-assign]
        self.tornado.start()
        self.install_executor(aloop)
        self.io_loop.add_callback(self.ready.set)
        try:
            self.io_loop.start()
        finally:
            try:
                aloop.run_until_complete(aloop.shutdown_asyncgens())
            except Exception:
                pass

    @property
    def executor_prefix(self) -> str:
        return f'panel-loop-{self.index}-exec'

    def install_executor(self, aloop: asyncio.AbstractEventLoop) -> None:
        # Bokeh offloads locked callbacks with asyncio.to_thread. Without a
        # Panel pool each loop gets its own named executor, so off-loop work
        # can be attributed to the loop that dispatched it.
        if state._thread_pool is not None:
            state._install_thread_pool(aloop)
        else:
            aloop.set_default_executor(ThreadPoolExecutor(
                max_workers=LOOP_EXECUTOR_WORKERS, thread_name_prefix=self.executor_prefix
            ))

    def start_thread(self) -> None:
        self.thread = threading.Thread(target=self._run, name=f'panel-loop-{self.index}', daemon=True)
        self.thread.start()

    def stop(self, timeout: float = 10) -> None:
        if self.thread is None or self.io_loop is None:
            return
        aloop = self.io_loop.asyncio_loop  # type: ignore[attr-defined]
        if aloop.is_closed() or not aloop.is_running():
            return

        async def _stop() -> None:
            assert self.http is not None and self.tornado is not None
            self.http.stop()
            await self.tornado.stop_async()

        try:
            asyncio.run_coroutine_threadsafe(_stop(), aloop).result(timeout)
        except Exception as e:
            log.warning('Stopping loop %d failed: %r', self.index, e)
        self.io_loop.add_callback(self.io_loop.stop)
        self.thread.join(timeout)


def _noop(*args, **kwargs) -> None:
    return None


class SessionRegistry:
    """Process-wide map of session id to the loop that owns the session."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._owners: dict[str, LoopWorker] = {}

    def owner(self, session_id: str) -> LoopWorker | None:
        return self._owners.get(session_id)

    def claim(self, session_id: str, worker: LoopWorker) -> LoopWorker:
        with self._lock:
            owner = self._owners.setdefault(session_id, worker)
            if owner is worker:
                worker.sessions += 1
                worker.sessions_created += 1
        return owner

    def release(self, session_id: str, worker: LoopWorker) -> bool:
        with self._lock:
            if self._owners.get(session_id) is not worker:
                return False
            del self._owners[session_id]
            worker.sessions -= 1
        return True

    def __len__(self) -> int:
        return len(self._owners)


REGISTRY = SessionRegistry()


class _Pending(t.NamedTuple):
    conn: socket.socket
    address: t.Any
    accepted: float


class Acceptor:
    """
    Owns the listening sockets, peeks at the head of every new connection
    and hands the socket to the loop that should serve it.
    """

    def __init__(self, group: LoopGroup, sockets: list[socket.socket]) -> None:
        self.group = group
        self.sockets = sockets
        self.selector = selectors.DefaultSelector()
        self.thread: threading.Thread | None = None
        self._stop = threading.Event()
        self._wake_r, self._wake_w = socket.socketpair()
        self._wake_r.setblocking(False)
        self.unparsed = 0
        self.unknown_session = 0
        self.accepted = 0

    def start(self) -> None:
        for sock in self.sockets:
            sock.setblocking(False)
            sock.listen(LISTEN_BACKLOG)
            self.selector.register(sock, selectors.EVENT_READ, None)
        self.selector.register(self._wake_r, selectors.EVENT_READ, 'wake')
        self.thread = threading.Thread(target=self._run, name='panel-acceptor', daemon=True)
        self.thread.start()

    def stop(self) -> None:
        self._stop.set()
        try:
            self._wake_w.send(b'x')
        except OSError:
            pass
        if self.thread is not None:
            self.thread.join(5)
        for sock in self.sockets:
            try:
                sock.close()
            except OSError:
                pass

    def _run(self) -> None:
        retry: list[_Pending] = []
        last_sweep = 0.0
        while not self._stop.is_set():
            try:
                events = self.selector.select(timeout=0.002 if retry else 0.5)
            except OSError:
                if self._stop.is_set():
                    return
                raise
            # Partial heads wait out one short select before being peeked again
            for pending in retry:
                self.selector.register(pending.conn, selectors.EVENT_READ, pending)
            retry = []
            now = time.monotonic()
            for key, _ in events:
                data = key.data
                if data is None:
                    self._accept(key.fileobj, now)  # type: ignore[arg-type]
                elif data == 'wake':
                    continue
                else:
                    self._peek(data, now, retry)
            if now - last_sweep > 1:
                last_sweep = now
                self._sweep_timeouts(now)

    def _accept(self, lsock: socket.socket, now: float) -> None:
        while True:
            try:
                conn, address = lsock.accept()
            except (BlockingIOError, InterruptedError):
                return
            except OSError as e:
                log.warning('accept failed: %r', e)
                return
            self.accepted += 1
            conn.setblocking(False)
            self.selector.register(conn, selectors.EVENT_READ, _Pending(conn, address, now))

    def _sweep_timeouts(self, now: float) -> None:
        for key in list(self.selector.get_map().values()):
            data = key.data
            if isinstance(data, _Pending) and now - data.accepted > HEAD_TIMEOUT_S:
                self.selector.unregister(data.conn)
                self.unparsed += 1
                log.warning('Request head from %s not received within %.0fs, routing to any loop',
                            data.address, HEAD_TIMEOUT_S)
                self._dispatch(self.group.choose(now), data)

    def _peek(self, pending: _Pending, now: float, retry: list[_Pending]) -> None:
        conn = pending.conn
        try:
            head = conn.recv(MAX_HEAD_BYTES, socket.MSG_PEEK)
        except (BlockingIOError, InterruptedError):
            return
        except OSError:
            self.selector.unregister(conn)
            conn.close()
            return
        if not head:
            self.selector.unregister(conn)
            conn.close()
            return
        end = head.find(b'\r\n\r\n')
        if end < 0:
            if len(head) < MAX_HEAD_BYTES:
                # Partial head: the data stays readable, so poll it again
                # shortly instead of spinning on a level-triggered selector.
                self.selector.unregister(conn)
                retry.append(pending)
                return
            self.selector.unregister(conn)
            self.unparsed += 1
            log.warning('Request head from %s exceeds %d bytes, routing to any loop', pending.address, MAX_HEAD_BYTES)
            self._dispatch(self.group.choose(now), pending)
            return
        self.selector.unregister(conn)
        self._dispatch(self._route(head[:end], now), pending)

    def _route(self, head: bytes, now: float) -> LoopWorker:
        group = self.group
        lines = head.split(b'\r\n')
        try:
            _, path, _ = lines[0].split(b' ', 2)
        except ValueError:
            self.unparsed += 1
            return group.choose(now)
        for prefix in group.pinned_prefixes:
            if path.startswith(prefix):
                return group.workers[0]
        upgrade = protocol = token = session_id = None
        for line in lines[1:]:
            name, _, value = line.partition(b':')
            name = name.strip().lower()
            if name == b'upgrade':
                upgrade = value.strip().lower()
            elif name == b'sec-websocket-protocol':
                protocol = value
            elif name == b'bokeh-token':
                token = value.strip().decode('ascii', 'replace')
            elif name == b'bokeh-session-id':
                session_id = value.strip().decode('ascii', 'replace')
        websocket = upgrade == b'websocket'
        if websocket and protocol is not None:
            parts = [p.strip() for p in protocol.split(b',')]
            if len(parts) == 2 and parts[0] == b'bokeh':
                token = parts[1].decode('ascii', 'replace')
        elif b'?' in path and token is None and session_id is None:
            # Session-bound HTTP requests (embed.json, autoload.js) carry the
            # token or session id as a header or a query argument.
            query = parse_qs(path.split(b'?', 1)[1].decode('latin-1'))
            token = (query.get('bokeh-token') or [None])[0]
            session_id = (query.get('bokeh-session-id') or [None])[0]
        if token is not None and session_id is None:
            try:
                session_id = get_session_id(token)
            except Exception:
                session_id = None
        if session_id is None:
            if websocket:
                log.warning('Websocket request for %r without a Bokeh token, routing to any loop', path)
                return group.choose(now)
            bare = path.split(b'?', 1)[0]
            page = b'/static/' not in bare and not bare.endswith(_ASSET_SUFFIXES)
            worker = group.choose(now, page=page)
            if TRACE:
                trace('route-http path=%s loop=%d', path.decode('latin-1')[:80], worker.index)
            return worker
        owner = REGISTRY.owner(session_id)
        if owner is None:
            # Unknown or expired session: the loop that receives it creates
            # a fresh session (Bokeh's create_session_if_needed) and claims it.
            self.unknown_session += 1
            if TRACE:
                trace('unknown session=%s websocket=%s', session_id, websocket)
            return group.choose(now)
        if websocket:
            owner.websockets_routed += 1
        if TRACE:
            trace('route-session session=%s websocket=%s path=%s loop=%d', session_id, websocket,
                  path.split(b'?')[0].decode('latin-1')[:80], owner.index)
        return owner

    def _dispatch(self, worker: LoopWorker, pending: _Pending) -> None:
        worker.connections += 1
        assert worker.io_loop is not None
        worker.io_loop.add_callback(worker.handle_connection, pending.conn, pending.address)


class _CloseConnection(OutputTransform):
    """
    Ask clients not to reuse HTTP connections. The acceptor routes a
    connection once, so a keep-alive connection opened for a static file
    could otherwise carry a session's ``embed.json`` request to a loop that
    does not own the session. (Tornado's ``no_keep_alive`` cannot be used:
    it also closes websockets after the 101 handshake.)
    """

    def transform_first_chunk(self, status_code, headers, chunk, finishing):
        if status_code != 101:
            headers['Connection'] = 'close'
        return status_code, headers, chunk


class LoopGroup:
    """The loops of one multi-loop Server plus its acceptor."""

    def __init__(self, server: t.Any, num_loops: int, tornado_factory: t.Callable[[], BokehTornado],
                 http_kwargs: dict[str, t.Any], sockets: list[socket.socket]) -> None:
        self.server = server
        self.workers = [LoopWorker(self, i) for i in range(num_loops)]
        self.tornado_factory = tornado_factory
        self.http_kwargs = http_kwargs
        self.sockets = sockets
        self.acceptor = Acceptor(self, sockets)
        self.pinned_prefixes: list[bytes] = []
        self._rr = 0
        self._choose_lock = threading.Lock()
        primary = self.workers[0]
        primary.io_loop = server._loop
        primary.http = server._http
        primary.attach(server._tornado)
        server._tornado.add_transform(_CloseConnection)
        for worker in self.workers[1:]:
            tornado = tornado_factory()
            tornado.use_xheaders = server._tornado.use_xheaders  # type: ignore[attr-defined]
            tornado.add_transform(_CloseConnection)
            worker.attach(tornado)
            worker.http = HTTPServer(tornado, **http_kwargs)

    def choose(self, now: float, page: bool = False) -> LoopWorker:
        """Least loaded loop (sessions plus recently routed requests), ties round-robin."""
        with self._choose_lock:
            n = len(self.workers)
            self._rr = (self._rr + 1) % n
            best = min(range(n), key=lambda i: (self.workers[i].load(now), (i - self._rr) % n))
            worker = self.workers[best]
            if page:
                worker.recent_routes.append(now)
        return worker

    def start(self) -> None:
        """Called on the main thread from Server.start, before loop 0 runs."""
        primary = self.workers[0]
        assert primary.io_loop is not None
        primary.install_executor(primary.io_loop.asyncio_loop)  # type: ignore[attr-defined]
        primary.ready.set()
        for worker in self.workers[1:]:
            worker.start_thread()
        for worker in self.workers[1:]:
            if not worker.ready.wait(30):
                raise RuntimeError(f'Event loop {worker.index} did not start')
        self.acceptor.start()
        log.info('Serving with %d session-owned event loops', len(self.workers))

    def stop(self) -> None:
        self.acceptor.stop()
        for worker in self.workers[1:]:
            worker.stop()

    def stats(self) -> dict[str, t.Any]:
        return {
            'loops': [
                {'index': w.index, 'thread': w.thread_name, 'sessions': w.sessions,
                 'sessions_created': w.sessions_created, 'ws_opened': w.ws_opened,
                 'connections': w.connections, 'websockets_routed': w.websockets_routed,
                 'thread_ident': (w.thread.ident if w.thread else threading.main_thread().ident)}
                for w in self.workers
            ],
            'registered': len(REGISTRY), 'accepted': self.acceptor.accepted,
            'unparsed': self.acceptor.unparsed, 'unknown_session': self.acceptor.unknown_session,
            'misrouted': MISROUTED[0],
        }


#: The active loop group of this process (one multi-loop server per process).
GROUP: LoopGroup | None = None
MISROUTED = [0]


def current_worker() -> LoopWorker | None:
    """The loop worker whose thread is calling, if any."""
    if GROUP is None:
        return None
    ident = threading.get_ident()
    for w in GROUP.workers:
        tid = w.thread.ident if w.thread else threading.main_thread().ident
        if tid == ident:
            return w
    return None


def document_worker(doc) -> LoopWorker | None:
    """The loop worker that owns a session Document."""
    session_context = getattr(doc, 'session_context', None)
    server_context = getattr(session_context, 'server_context', None)
    app_context = getattr(server_context, 'application_context', None)
    return getattr(app_context, '_panel_loop_worker', None)


class _DeferredHTTPServer(HTTPServer):
    """HTTPServer whose listening sockets are handed to the acceptor instead of the IOLoop."""

    _captured_sockets: list[socket.socket]

    def add_sockets(self, sockets: t.Iterable[socket.socket]) -> None:
        self._captured_sockets = list(sockets)


class _Construction:
    def __init__(self) -> None:
        self.tornado_args: tuple = ()
        self.tornado_kwargs: dict[str, t.Any] = {}
        self.http_kwargs: dict[str, t.Any] = {}
        self.sockets: list[socket.socket] = []

    def tornado_factory(self) -> BokehTornado:
        kwargs = dict(self.tornado_kwargs)
        if kwargs.get('extra_patterns') is not None:
            # BokehTornado extends extra_patterns in place
            kwargs['extra_patterns'] = list(kwargs['extra_patterns'])
        return _BokehTornado(*self.tornado_args, **kwargs)


_BokehTornado = bk_server.BokehTornado
_construction_lock = threading.Lock()


@contextmanager
def multi_loop_construction() -> t.Iterator[_Construction]:
    """
    BOKEH UPSTREAM: Bokeh's Server builds exactly one BokehTornado and
    one listening HTTPServer. While a multi-loop Server is constructed this
    records the arguments Bokeh computes for both (so every loop gets an
    identical BokehTornado) and keeps the bound sockets away from the
    IOLoop so the acceptor can own them. Upstream this would be a
    ``num_loops`` option (or tornado-app/HTTPServer factories) on Server.
    """
    capture = _Construction()

    def tornado_recorder(*args, **kwargs):
        capture.tornado_args = args
        capture.tornado_kwargs = dict(kwargs)
        if kwargs.get('extra_patterns') is not None:
            capture.tornado_kwargs['extra_patterns'] = list(kwargs['extra_patterns'])
        return _BokehTornado(*args, **kwargs)

    class Recorder(_DeferredHTTPServer):
        def initialize(self, *args, **kwargs):  # type: ignore[override]
            capture.http_kwargs = dict(kwargs)
            super().initialize(*args, **kwargs)

        def add_sockets(self, sockets):
            # HTTPServer.start() calls add_sockets with no sockets first
            super().add_sockets(sockets)
            if self._captured_sockets:
                capture.sockets = self._captured_sockets

    with _construction_lock:
        old_tornado, old_http = bk_server.BokehTornado, bk_server.HTTPServer
        bk_server.BokehTornado = tornado_recorder  # type: ignore[assignment,misc]
        bk_server.HTTPServer = Recorder  # type: ignore[misc]
        try:
            yield capture
        finally:
            bk_server.BokehTornado = old_tornado  # type: ignore[misc]
            bk_server.HTTPServer = old_http  # type: ignore[misc]


def create_group(server: t.Any, num_loops: int, capture: _Construction) -> LoopGroup:
    global GROUP
    if GROUP is not None:
        raise RuntimeError('Only one multi-loop server per process is supported.')
    GROUP = LoopGroup(server, num_loops, capture.tornado_factory, capture.http_kwargs, capture.sockets)
    from ..config import config
    if config._admin:
        GROUP.pinned_prefixes.append((server.prefix + config._admin_path).encode())
    return GROUP


# BOKEH UPSTREAM: ApplicationContext has no hook for "a session id is being
# created here" / "this session was discarded". The registry needs both, the
# claim before the page that carries the token is returned.

_bk_create_session_if_needed = ApplicationContext.create_session_if_needed
_bk_discard_session = ApplicationContext._discard_session


async def _create_session_if_needed(self, session_id, request=None, token=None):
    worker = getattr(self, '_panel_loop_worker', None)
    if worker is None:
        return await _bk_create_session_if_needed(self, session_id, request, token)
    if session_id in self._sessions or session_id in self._pending_sessions:
        return await _bk_create_session_if_needed(self, session_id, request, token)
    owner = REGISTRY.claim(session_id, worker)
    if owner is not worker:
        MISROUTED[0] += 1
        log.warning('Session %s is owned by loop %d but loop %d was asked to create it (%s %s)',
                    session_id, owner.index, worker.index, getattr(request, 'method', None),
                    getattr(request, 'uri', None))
    elif TRACE:
        trace('create session=%s loop=%d thread=%s', session_id, worker.index,
                 threading.current_thread().name)
    try:
        return await _bk_create_session_if_needed(self, session_id, request, token)
    except BaseException:
        if session_id not in self._sessions:
            REGISTRY.release(session_id, worker)
        raise


async def _discard_session(self, session, should_discard):
    await _bk_discard_session(self, session, should_discard)
    worker = getattr(self, '_panel_loop_worker', None)
    if worker is not None and self._sessions.get(session.id) is not session:
        if REGISTRY.release(session.id, worker) and TRACE:
            trace('discard session=%s loop=%d thread=%s', session.id, worker.index,
                     threading.current_thread().name)


ApplicationContext.create_session_if_needed = _create_session_if_needed  # type: ignore[method-assign]
ApplicationContext._discard_session = _discard_session  # type: ignore[method-assign]
