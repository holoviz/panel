"""Experimental session-owned Tornado loops for ``panel serve --num-loops``.

One acceptor peeks at each HTTP head without consuming it. Each worker
owns a BokehTornado, its sessions and all connections to those sessions.
Loop zero is the server's original loop, including setup and admin hooks.
"""
from __future__ import annotations

import asyncio
import logging
import selectors
import socket
import sys
import threading
import time

from collections import deque
from concurrent.futures import Future, ThreadPoolExecutor
from contextlib import ExitStack
from typing import TYPE_CHECKING, Any

from bokeh.document.document import _no_op_callback
from bokeh.document.events import SessionCallbackRemoved
from bokeh.resources import server_url
from bokeh.server.callbacks import NextTickCallback, TimeoutCallback
from bokeh.server.server import BaseServer, _ServerOpts
from bokeh.server.tornado import BokehTornado
from bokeh.server.util import bind_sockets, create_hosts_allowlist
from tornado.httpserver import HTTPServer
from tornado.ioloop import IOLoop
from tornado.web import OutputTransform

from ..config import config
from .admin_auth import is_admin_application
from .server import _match_subpath_routes_last
from .state import state
from .sticky import (
    _MAX_RETRY, ACCEPT_BATCH, HEAD_TIMEOUT, MAX_HEAD_BYTES, MAX_PENDING,
    _Pending, parse_request_head,
)
from .threads import _SHUTDOWN_TIMEOUT

if TYPE_CHECKING:
    from bokeh.server.contexts import ApplicationContext
    from bokeh.server.session import ServerSession

    from .callbacks import PeriodicCallback
    from .server import Server

log = logging.getLogger(__name__)

_ASSETS = (b'.js', b'.mjs', b'.css', b'.map', b'.png', b'.svg', b'.ico', b'.woff', b'.woff2', b'.ttf', b'.json')


def validate_options(num_loops, *, server='tornado', num_procs=1, ssl_certfile=None,
                     unix_socket=None, reuse_sessions=False, autoreload=False):
    if num_loops < 1:
        raise ValueError('--num-loops must be a positive integer.')
    if server != 'tornado':
        raise ValueError('--num-loops is only supported with --server tornado.')
    if ssl_certfile:
        raise ValueError('--num-loops does not support --ssl-certfile. Terminate TLS at a reverse proxy instead.')
    for flag, incompatible in (
        ('--num-procs', num_procs != 1), ('--unix-socket', unix_socket),
        ('--reuse-sessions', reuse_sessions), ('--autoreload/--dev', autoreload),
    ):
        if incompatible:
            raise ValueError(f'--num-loops cannot be combined with {flag}.')


def _release_one_shot(event):
    # BOKEH UPSTREAM: remove_then_invoke closes over the callback object.
    # The server already holds a separate copy of the scheduled callable.
    if isinstance(event, SessionCallbackRemoved) and isinstance(event.callback, (NextTickCallback, TimeoutCallback)):
        event.callback._callback = _no_op_callback


def _attach_context(context: ApplicationContext, worker: LoopWorker) -> None:
    # BOKEH UPSTREAM: hook the shielded creation task, not its cancellable HTTP waiter.
    create = context._create_session
    discard = context._discard_session

    async def create_session(session_id, request=None, token=None):
        worker.group.claim(session_id, worker, context.url)
        try:
            session = await create(session_id, request, token)
        finally:
            if session_id not in context._sessions:
                worker.group.release(session_id, context.url, None)
        worker.group.register(session, context.url)
        session.document.on_change(_release_one_shot)
        return session

    async def discard_session(session, should_discard):
        if context._sessions.get(session.id) is not session:
            return
        await discard(session, should_discard)
        if context._sessions.get(session.id) is not session:
            worker.group.release(session.id, context.url, session)

    context._create_session = create_session  # type: ignore[method-assign]
    context._discard_session = discard_session  # type: ignore[method-assign]
    if worker.index:
        # BOKEH UPSTREAM: run process lifecycle hooks only once, on loop zero.
        context.run_load_hook = lambda: None  # type: ignore[method-assign]
        context.run_unload_hook = lambda: None  # type: ignore[method-assign]


class _SingleRequestHTTPServer(HTTPServer):
    def start_request(self, server_conn, request_conn):
        # Closing the stream alone still lets Tornado dispatch buffered requests.
        async def read_once(delegate):
            del request_conn.read_response  # Restore Tornado's method and break the closure cycle.
            await request_conn.read_response(delegate)
            if request_conn.stream is not None:  # WebSocket upgrades detach the stream.
                request_conn.close()
            return False

        request_conn.read_response = read_once
        return super().start_request(server_conn, request_conn)


class _CloseConnection(OutputTransform):
    def __init__(self, request):
        self.request = request

    def transform_first_chunk(self, status_code, headers, chunk, finishing):
        if status_code != 101:
            # Tornado's no_keep_alive also closes upgrades. The response header alone doesn't close the socket.
            if hasattr(self.request.connection, '_disconnect_on_finish'):
                self.request.connection._disconnect_on_finish = True
            if self.request.version == 'HTTP/1.0':
                # Tornado echoes HTTP/1.0 keep-alive when it writes the headers.
                self.request.headers['Connection'] = 'close'
            headers['Connection'] = 'close'
        return status_code, headers, chunk


class _LoopApplication(BokehTornado):
    def client_lost(self, connection):
        if self._stopping:
            # Bokeh detaches the session before Tornado calls WSHandler.on_close.
            handler = connection._socket
            handler.connection = None
            handler.close(1001)
        super().client_lost(connection)


class LoopWorker:
    io_loop: IOLoop

    def __init__(self, group: LoopGroup, index: int, app: BokehTornado, http: HTTPServer):
        self.group = group
        self.index = index
        self.app = app
        self.http = http
        self.sessions = 0
        self.recent: deque[float] = deque()
        self.ready: Future[None] = Future()
        self.finished: Future[None] = Future()
        self.wait = True
        self.thread = threading.Thread(target=self.run, name=f'panel-loop-{index}', daemon=True)
        app.add_transform(_CloseConnection)
        for context in app.applications.values():
            _attach_context(context, self)

    def load(self, now: float) -> int:
        # Include page bursts before their sessions have registered.
        while self.recent and now - self.recent[0] > 2:
            self.recent.popleft()
        return self.sessions + len(self.recent)

    def install_executor(self) -> None:
        loop = self.io_loop.asyncio_loop  # type: ignore[attr-defined]
        if state._thread_pool is not None:
            state._install_thread_pool(loop)
        elif self.index or not loop.is_running():
            # The asyncio default scales with CPU count, per loop.
            loop.set_default_executor(ThreadPoolExecutor(max_workers=4, thread_name_prefix=f'panel-loop-{self.index}-exec'))

    def run(self) -> None:
        try:
            self.io_loop = IOLoop(make_current=False)
            try:
                self.io_loop.run_sync(self.serve)
            finally:
                self.io_loop.close(all_fds=True)
        except Exception as exc:
            if self.ready.done():
                raise
            self.ready.set_exception(exc)
        finally:
            if not self.finished.cancelled():
                self.finished.set_result(None)

    async def serve(self) -> None:
        self.install_executor()
        self.shutdown = asyncio.Event()
        self.app.initialize(self.io_loop)
        self.app.start()
        self.ready.set_result(None)
        if not self.group.acceptor.stopped.is_set():
            await self.shutdown.wait()
        self.http.stop()
        try:
            if self.wait:
                await self.app.stop_async()
            else:
                self.app.stop(wait=False)
            await self.http.close_all_connections()
        finally:
            # HTTPServer doesn't track upgraded WebSockets. Only this worker owns the loop.
            tasks = asyncio.all_tasks() - {asyncio.current_task()}
            for task in tasks:
                task.cancel()
            if tasks:
                await asyncio.wait(tasks, timeout=_SHUTDOWN_TIMEOUT)


class Acceptor:
    def __init__(self, group: LoopGroup, sockets: list[socket.socket]):
        self.group = group
        self.sockets = sockets
        self.thread = threading.Thread(target=self.run, name='panel-acceptor', daemon=True)
        self.stopped = threading.Event()
        self.start_lock = threading.Lock()
        self.selector = selectors.DefaultSelector()
        # Windows select() can watch at most 512 sockets, including the listeners.
        self.max_pending = 512 - len(sockets) if sys.platform == 'win32' else MAX_PENDING
        self.pending: dict[socket.socket, tuple[Any, _Pending]] = {}

    def stop(self) -> None:
        with self.start_lock:
            self.stopped.set()
            if self.thread.ident is not None:
                self.thread.join()
            self.selector.close()
            for listener in self.sockets:
                listener.close()

    def run(self) -> None:
        try:
            for listener in self.sockets:
                self.selector.register(listener, selectors.EVENT_READ)
            timeout = 0.1
            while not self.stopped.is_set():
                timeout = self._poll(timeout)
        finally:
            for conn in self.pending:
                conn.close()
            self.pending.clear()

    def _poll(self, timeout: float) -> float:
        events = self.selector.select(timeout)
        now = time.monotonic()
        for key, _ in events:
            if key.data is None:
                self.accept(key.fileobj)  # type: ignore[arg-type]
            elif key.data.sock in self.pending:
                self.selector.unregister(key.fileobj)
                key.data.retry_at = now
        return self._check_pending(now)

    def _drop(self, conn: socket.socket) -> None:
        _, pending = self.pending.pop(conn)
        if not pending.retry_at:
            self.selector.unregister(conn)
        conn.close()

    def _check_pending(self, now: float) -> float:
        timeout = 0.1
        for conn, (address, pending) in list(self.pending.items()):
            if now >= pending.deadline:
                self._drop(conn)
                continue
            timeout = min(timeout, pending.deadline - now)
            if not pending.retry_at:
                continue
            if now >= pending.retry_at:
                routed = self.peek(conn, address, now)
                if routed is None:
                    pending.retry_at = 0
                    self.selector.register(conn, selectors.EVENT_READ, pending)
                    continue
                if routed:
                    del self.pending[conn]
                    continue
                # MSG_PEEK leaves partial heads readable, so back off between retries.
                pending.retry_at = now + pending.delay
                pending.delay = min(pending.delay * 2, _MAX_RETRY)
            timeout = min(timeout, pending.retry_at - now)
        return timeout

    def accept(self, listener: socket.socket) -> None:
        for _ in range(ACCEPT_BATCH):
            try:
                conn, address = listener.accept()
            except BlockingIOError:
                break
            except OSError:
                log.exception('Could not accept connection')
                break
            conn.setblocking(False)
            if len(self.pending) >= self.max_pending:
                self._drop(next(iter(self.pending)))
            pending = _Pending(conn, time.monotonic() + HEAD_TIMEOUT)
            self.pending[conn] = (address, pending)
            self.selector.register(conn, selectors.EVENT_READ, pending)

    def peek(self, conn: socket.socket, address: Any, now: float) -> bool | None:
        try:
            data = conn.recv(MAX_HEAD_BYTES, socket.MSG_PEEK)
        except BlockingIOError:  # cleanup: ignore[silent-except] Re-arm the selector after a spurious wakeup.
            return None
        except OSError:
            conn.close()
            return True
        try:
            head = parse_request_head(data)
            if head is None:
                if data and len(data) < MAX_HEAD_BYTES:
                    return False
                conn.close()
                return True
            request = data.partition(b'\r\n')[0].split()
            path = request[1].partition(b'?')[0] if len(request) >= 2 else b''
            worker = self.group.route(path, head.session_id, now)
            if worker.finished.done():
                conn.close()
                return True
            # BOKEH UPSTREAM: Tornado must wrap the socket on the destination loop.
            worker.io_loop.add_callback(worker.http._handle_connection, conn, address)
        except Exception:  # cleanup: ignore[blind-except] One bad connection must not stop the acceptor.
            log.exception('Could not route connection from %r', address)
            conn.close()
        return True


class LoopGroup:
    def __init__(self, server: Server, num_loops: int, applications, io_loop=None,
                 http_server_kwargs=None, **kwargs):
        # BOKEH UPSTREAM: capture Server's resolved options once. BaseServer
        # accepts non-listening pairs without swapping process-wide factories.
        opts = _ServerOpts(kwargs)
        http_kwargs = dict(http_server_kwargs or {})
        http_kwargs.setdefault('xheaders', opts.use_xheaders)
        validate_options(
            num_loops, num_procs=opts.num_procs, unix_socket=opts.unix_socket,
            ssl_certfile=opts.ssl_certfile or http_kwargs.get('ssl_options'),
            reuse_sessions=config.reuse_sessions, autoreload=config.autoreload or kwargs.get('autoreload'),
        )
        self.workers: list[LoopWorker] = []
        self.owners: dict[str, LoopWorker] = {}
        self.sessions: dict[str, dict[str, ServerSession | None]] = {}
        self._lock = threading.Lock()
        self._next = 0
        self.admin_paths: set[bytes] = set()
        self._busy_cleanup: PeriodicCallback | None = None
        with ExitStack() as cleanup:
            sockets, server._port = bind_sockets(opts.address, opts.port)
            for listener in sockets:
                cleanup.callback(listener.close)
                # Each new session opens both a page and a websocket.
                listener.listen(2048)
            server._address = opts.address
            server._absolute_url = server_url(opts.address, server.port, False)
            origins = create_hosts_allowlist(opts.allow_websocket_origin, server.port)
            patterns = kwargs.pop('extra_patterns', None)
            for index in range(num_loops):
                app = _LoopApplication(
                    applications, extra_websocket_origins=origins, absolute_url=server._absolute_url,
                    prefix=opts.prefix, index=opts.index, extra_patterns=list(patterns or ()),
                    websocket_max_message_size_bytes=opts.websocket_max_message_size, **kwargs,
                )
                app.use_xheaders = opts.use_xheaders  # type: ignore[attr-defined]
                _match_subpath_routes_last(app)
                http = _SingleRequestHTTPServer(app, **http_kwargs)
                self.workers.append(LoopWorker(self, index, app, http))
            primary = self.workers[0]
            primary.io_loop = io_loop or IOLoop.current()
            BaseServer.__init__(server, primary.io_loop, primary.app, primary.http)
            for path, context in primary.app.applications.items():
                if is_admin_application(context.application):
                    self.admin_paths.add((server.prefix + path).encode())
            if state._admin_context and state._admin_context.url:
                self.admin_paths.add((server.prefix + state._admin_context.url).encode())
            self.acceptor = Acceptor(self, sockets)
            cleanup.pop_all()

    def claim(self, session_id: str, worker: LoopWorker, path: str) -> None:
        with self._lock:
            if self.owners.setdefault(session_id, worker) is not worker:
                raise RuntimeError('Session belongs to another event loop')
            # Different applications may use the same explicit session id.
            sessions = self.sessions.setdefault(session_id, {})
            if path not in sessions:
                worker.sessions += 1
            sessions[path] = None

    def register(self, session: ServerSession, path: str) -> None:
        with self._lock:
            self.sessions[session.id][path] = session

    def release(self, session_id: str, path: str, session: ServerSession | None) -> None:
        with self._lock:
            # An async destroy hook may have yielded to a replacement session.
            sessions = self.sessions.get(session_id)
            if not sessions or sessions.get(path) is not session:
                return
            self.owners[session_id].sessions -= 1
            del sessions[path]
            if not sessions:
                del self.sessions[session_id]
                del self.owners[session_id]

    def get_sessions(self, path: str | None) -> list[ServerSession]:
        if path is not None and path not in self.workers[0].app.app_paths:
            raise ValueError(f'Application {path} does not exist on this server')
        with self._lock:
            return [
                session for apps in self.sessions.values() for url, session in apps.items()
                if session is not None and (path is None or path == url)
            ]

    def route(self, path: bytes, session_id: str | None, now: float) -> LoopWorker:
        if any(path == admin or path.startswith(admin + b'/') for admin in self.admin_paths):
            return self.workers[0]
        with self._lock:
            if session_id is not None and session_id in self.owners:
                return self.owners[session_id]
            available = [worker for worker in self.workers if not worker.finished.done()]
            if session_id:
                # Concurrent first requests for an explicit id must also agree.
                return available[hash(session_id) % len(available)]
            n = len(self.workers)
            worker = min(available, key=lambda w: (w.load(now), (w.index - self._next) % n))
            self._next = (worker.index + 1) % n
            if b'/static/' not in path and not path.endswith(_ASSETS):
                worker.recent.append(now)
            return worker

    def start(self) -> None:
        self.workers[0].install_executor()
        try:
            for worker in self.workers[1:]:
                worker.thread.start()
            for worker in self.workers[1:]:
                worker.ready.result(timeout=30)
            self.workers[0].io_loop.add_callback(self._start_acceptor)
        except Exception:
            self.stop()
            raise

    def _start_acceptor(self) -> None:
        with self.acceptor.start_lock:
            if self.acceptor.stopped.is_set():
                return
            # Otherwise the first busy event can bind process cleanup to a worker.
            with state._busy_lock:
                self._busy_cleanup = state._prepare_busy_cleanup()
            if self._busy_cleanup is not None:
                self._busy_cleanup.start()
            self.acceptor.thread.start()

    def _begin_shutdown(self, wait: bool = True) -> None:
        workers = self.workers[1:]
        # A starting worker can see the acceptor stop before it waits for shutdown.
        for worker in workers:
            worker.wait = wait
        self.acceptor.stop()
        for worker in workers:
            if worker.ready.done() and not worker.ready.exception() and not worker.finished.done():
                worker.io_loop.add_callback(worker.shutdown.set)

    def _stop_busy_cleanup(self) -> None:
        with state._busy_lock:
            if self._busy_cleanup is None or state._busy_cleanup_scheduled is not self._busy_cleanup:
                return
            type(state)._busy_cleanup_scheduled = None
        self._busy_cleanup.stop()

    def stop(self, wait: bool = True) -> None:
        self._begin_shutdown(wait)
        if wait:
            for worker in self.workers[1:]:
                if worker.thread.ident is not None:
                    worker.thread.join()
        self._stop_busy_cleanup()

    async def stop_async(self) -> None:
        self._begin_shutdown()
        started = [w for w in self.workers[1:] if w.thread.ident is not None]
        try:
            await asyncio.gather(*(asyncio.wrap_future(w.finished) for w in started))
            for worker in started:
                worker.thread.join()
        finally:
            self._stop_busy_cleanup()
