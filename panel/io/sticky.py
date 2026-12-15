"""
Sticky routing for ``panel serve --num-procs``.

The parent process keeps the public listening sockets and never serves
requests itself. It peeks at the head of every new connection without
consuming it, picks a worker and hands the connected socket to that
worker over a Unix socketpair (``SCM_RIGHTS``). The worker wraps the
socket in an ``IOStream`` and passes it to its ``HTTPServer`` as if it
had accepted the connection itself, so no bytes are proxied.

A page request and the websocket it opens therefore reach the same
worker, and a browser keeps talking to one worker across reloads and
reconnects.
"""
from __future__ import annotations

import errno
import logging
import os
import selectors
import signal
import socket
import sys
import time

from collections import OrderedDict
from contextlib import contextmanager
from dataclasses import dataclass, field
from http.cookies import CookieError, SimpleCookie
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator, Mapping

    from tornado.httputil import HTTPHeaders, HTTPServerRequest

log = logging.getLogger(__name__)

COOKIE_NAME = 'panel_worker'

MAX_HEAD_BYTES = 65536
HEAD_TIMEOUT = 10.0
MAX_PENDING = 1024
MAX_SESSIONS = 100_000
MAX_RESTARTS = 100
LOAD_REPORT_INTERVAL = 1000

_FIRST_RETRY = 0.005
_MAX_RETRY = 0.2


@dataclass
class RequestHead:

    method: str = ''
    path: str = ''
    cookies: dict[str, str] = field(default_factory=dict)
    websocket: bool = False
    protocols: list[str] = field(default_factory=list)


def parse_request_head(data: bytes) -> RequestHead | None:
    """
    Parses the request line and headers of a peeked HTTP request.

    Returns None while the head is incomplete.
    """
    end = data.find(b'\r\n\r\n')
    if end < 0:
        return None
    lines = data[:end].decode('latin-1').split('\r\n')
    head = RequestHead()
    request_line = lines[0].split(' ')
    if len(request_line) >= 2:
        head.method, head.path = request_line[0], request_line[1]
    upgrade = False
    for line in lines[1:]:
        name, sep, value = line.partition(':')
        if not sep:
            continue
        name, value = name.strip().lower(), value.strip()
        if name == 'cookie':
            head.cookies.update(_parse_cookies(value))
        elif name == 'upgrade':
            upgrade = value.lower() == 'websocket'
        elif name == 'sec-websocket-protocol':
            head.protocols.extend(p.strip() for p in value.split(',') if p.strip())
    head.websocket = upgrade
    return head


def _parse_cookies(value: str) -> dict[str, str]:
    cookie: SimpleCookie = SimpleCookie()
    try:
        cookie.load(value)
    except CookieError:
        return {}
    return {key: morsel.value for key, morsel in cookie.items()}


def session_id_from_protocols(protocols: list[str]) -> str | None:
    """
    Extracts the Bokeh session id from the token a Bokeh client sends
    in the ``Sec-WebSocket-Protocol`` header (``bokeh, <token>``).
    """
    if len(protocols) != 2 or protocols[0] != 'bokeh':
        return None
    from bokeh.util.token import get_session_id
    try:
        return get_session_id(protocols[1])
    except Exception:
        return None


def choose_worker(
    head: RequestHead | None,
    alive: list[bool],
    loads: list[int],
    sessions: Mapping[str, int],
    cookie_name: str = COOKIE_NAME,
    start: int = 0,
) -> int | None:
    """
    Picks the worker for a request.

    Websocket upgrades go to the worker holding their Bokeh session,
    then requests go to the worker named by the cookie, and otherwise
    to the least loaded live worker (ties broken round robin from
    ``start``). Returns None when no worker is alive.
    """
    if head is not None:
        if head.websocket:
            session_id = session_id_from_protocols(head.protocols)
            index = sessions.get(session_id) if session_id else None
            if index is not None and alive[index]:
                return index
        value = head.cookies.get(cookie_name, '')
        if value.isdigit() and int(value) < len(alive) and alive[int(value)]:
            return int(value)
    n = len(alive)
    candidates = [(start + i) % n for i in range(n) if alive[(start + i) % n]]
    if not candidates:
        return None
    return min(candidates, key=lambda i: loads[i])


def worker_cookie(index: int, path: str, cookie_name: str = COOKIE_NAME) -> str:
    return f'{cookie_name}={index}; Path={path or "/"}; HttpOnly; SameSite=Lax'


def cookie_transform(index: int, path: str, cookie_name: str = COOKIE_NAME) -> type:
    """
    Returns a tornado output transform that sets the worker cookie on
    responses from requests that did not carry it already.
    """
    from tornado.web import OutputTransform

    value = str(index)
    header = worker_cookie(index, path, cookie_name)

    class WorkerCookieTransform(OutputTransform):

        def __init__(self, request: HTTPServerRequest):
            self._request = request

        def transform_first_chunk(
            self, status_code: int, headers: HTTPHeaders, chunk: bytes, finishing: bool
        ) -> tuple[int, HTTPHeaders, bytes]:
            cookie = self._request.cookies.get(cookie_name)
            if cookie is None or cookie.value != value:
                headers.add('Set-Cookie', header)
            return status_code, headers, chunk

    return WorkerCookieTransform


@dataclass
class _Pending:

    sock: socket.socket
    deadline: float
    retry_at: float = 0.0
    delay: float = _FIRST_RETRY


class StickyDispatcher:
    """
    Forks the worker processes and routes connections to them.

    ``start`` returns the worker index in each worker. In the parent it
    runs the dispatch loop and exits the process when the workers are
    gone, like ``tornado.process.fork_processes``.
    """

    def __init__(
        self,
        sockets: list[socket.socket],
        num_procs: int,
        cookie_name: str = COOKIE_NAME,
        head_timeout: float = HEAD_TIMEOUT,
        max_restarts: int = MAX_RESTARTS,
    ):
        self.sockets = sockets
        self.num_procs = num_procs
        self.cookie_name = cookie_name
        self.head_timeout = head_timeout
        self.max_restarts = max_restarts
        self.pids: list[int | None] = [None] * num_procs
        self.alive = [False] * num_procs
        self.loads = [0] * num_procs
        self.controls: list[socket.socket | None] = [None] * num_procs
        self.sessions: OrderedDict[str, int] = OrderedDict()
        self._buffers = [b''] * num_procs
        self._pending: dict[int, _Pending] = {}
        self._selector: selectors.BaseSelector | None = None
        self._next = 0
        self._restarts = 0
        self._stopping = False
        self.control: socket.socket | None = None

    def start(self) -> int:
        self._selector = selectors.DefaultSelector()
        for sock in self.sockets:
            sock.setblocking(False)
            self._selector.register(sock, selectors.EVENT_READ, ('listen', None))
        for index in range(self.num_procs):
            if self._spawn(index):
                return index
        code = self._run()
        sys.exit(code)

    def _spawn(self, index: int) -> bool:
        parent, child = socket.socketpair(socket.AF_UNIX, socket.SOCK_STREAM)
        pid = os.fork()
        if pid == 0:
            parent.close()
            self._become_worker(index, child)
            return True
        child.close()
        parent.setblocking(False)
        self.pids[index] = pid
        self.controls[index] = parent
        self.alive[index] = True
        self.loads[index] = 0
        self._buffers[index] = b''
        assert self._selector is not None
        self._selector.register(parent, selectors.EVENT_READ, ('control', index))
        return False

    def _become_worker(self, index: int, control: socket.socket) -> None:
        import tornado.process
        if self._selector is not None:
            self._selector.close()
        for sock in self.sockets:
            sock.close()
        for other in self.controls:
            if other is not None:
                other.close()
        for pending in self._pending.values():
            pending.sock.close()
        self._pending.clear()
        signal.signal(signal.SIGINT, signal.default_int_handler)
        signal.signal(signal.SIGTERM, signal.SIG_DFL)
        tornado.process._task_id = index
        self.control = control

    def _run(self) -> int:
        signal.signal(signal.SIGINT, self._on_signal)
        signal.signal(signal.SIGTERM, self._on_signal)
        assert self._selector is not None
        while not self._stopping:
            now = time.monotonic()
            timeout = 0.5
            for pending in self._pending.values():
                due = min(pending.deadline, pending.retry_at or pending.deadline)
                timeout = min(timeout, max(due - now, 0))
            try:
                events = self._selector.select(timeout)
            except InterruptedError:
                continue
            # Session reports are read before new heads so that a
            # websocket opened right after its page finds its session.
            events.sort(key=lambda e: {'control': 0, 'listen': 1, 'conn': 2}[e[0].data[0]])
            for key, _ in events:
                kind, value = key.data
                if kind == 'control':
                    self._read_control(value)
                elif kind == 'listen':
                    self._accept(key.fileobj)  # type: ignore[arg-type]
                elif value in self._pending:
                    self._peek(self._pending[value])
            self._check_pending()
            if not self._reap():
                return 0
        return self._shutdown()

    def _on_signal(self, signum: int, frame: Any) -> None:
        self._stopping = True

    def _shutdown(self) -> int:
        for pid in self.pids:
            if pid is not None:
                try:
                    os.kill(pid, signal.SIGTERM)
                except ProcessLookupError:
                    pass
        for pid in self.pids:
            if pid is not None:
                try:
                    os.waitpid(pid, 0)
                except ChildProcessError:
                    pass
        return 0

    def _accept(self, listener: socket.socket) -> None:
        while True:
            try:
                conn, _ = listener.accept()
            except (BlockingIOError, InterruptedError):
                return
            except OSError as e:
                if e.errno in (errno.ECONNABORTED, errno.EMFILE, errno.ENFILE):
                    return
                raise
            if len(self._pending) >= MAX_PENDING:
                # Under a flood of slow clients degrade to unsticky
                # routing rather than refusing connections.
                self._dispatch(conn, None)
                continue
            conn.setblocking(False)
            now = time.monotonic()
            pending = _Pending(conn, now + self.head_timeout)
            self._pending[conn.fileno()] = pending
            assert self._selector is not None
            self._selector.register(conn, selectors.EVENT_READ, ('conn', conn.fileno()))
            self._peek(pending)

    def _peek(self, pending: _Pending) -> None:
        try:
            data = pending.sock.recv(MAX_HEAD_BYTES, socket.MSG_PEEK)
        except (BlockingIOError, InterruptedError):
            return
        except OSError:
            self._drop(pending)
            pending.sock.close()
            return
        if not data:
            self._drop(pending)
            pending.sock.close()
            return
        head = parse_request_head(data)
        if head is not None or len(data) >= MAX_HEAD_BYTES:
            self._drop(pending)
            self._dispatch(pending.sock, head)
            return
        # Peeking leaves the bytes in the socket so it stays readable;
        # back off instead of spinning until more of the head arrives.
        assert self._selector is not None
        if not pending.retry_at:
            self._selector.unregister(pending.sock)
        pending.retry_at = time.monotonic() + pending.delay
        pending.delay = min(pending.delay * 2, _MAX_RETRY)

    def _drop(self, pending: _Pending) -> None:
        self._pending.pop(pending.sock.fileno(), None)
        if not pending.retry_at:
            assert self._selector is not None
            self._selector.unregister(pending.sock)

    def _check_pending(self) -> None:
        now = time.monotonic()
        for pending in list(self._pending.values()):
            if pending.deadline <= now:
                # Let the worker apply its own timeouts to idle and
                # slow clients.
                self._drop(pending)
                self._dispatch(pending.sock, None)
            elif pending.retry_at and pending.retry_at <= now:
                pending.retry_at = 0.0
                assert self._selector is not None
                self._selector.register(pending.sock, selectors.EVENT_READ, ('conn', pending.sock.fileno()))
                self._peek(pending)

    def _dispatch(self, conn: socket.socket, head: RequestHead | None) -> None:
        tried: set[int] = set()
        while True:
            alive = [a and i not in tried for i, a in enumerate(self.alive)]
            index = choose_worker(
                head, alive, self.loads, self.sessions, self.cookie_name, self._next
            )
            if index is None:
                conn.close()
                return
            control = self.controls[index]
            assert control is not None
            try:
                socket.send_fds(control, [b'\0'], [conn.fileno()])
            except OSError:
                tried.add(index)
                continue
            self._next = (index + 1) % self.num_procs
            self.loads[index] += 1
            conn.close()
            return

    def _read_control(self, index: int) -> None:
        control = self.controls[index]
        if control is None:
            return
        try:
            data = control.recv(65536)
        except (BlockingIOError, InterruptedError):
            return
        except OSError:
            data = b''
        if not data:
            self._lost(index)
            return
        buffer = self._buffers[index] + data
        *lines, self._buffers[index] = buffer.split(b'\n')
        for line in lines:
            kind, payload = line[:1], line[1:].decode('ascii', 'replace')
            if kind == b'L' and payload.isdigit():
                self.loads[index] = int(payload)
            elif kind == b'S' and payload:
                self.sessions[payload] = index
                self.sessions.move_to_end(payload)
                if len(self.sessions) > MAX_SESSIONS:
                    self.sessions.popitem(last=False)

    def _lost(self, index: int) -> None:
        self.alive[index] = False
        control = self.controls[index]
        if control is not None:
            assert self._selector is not None
            self._selector.unregister(control)
            control.close()
            self.controls[index] = None

    def _reap(self) -> bool:
        """Collects exited workers, restarts crashed ones and returns
        whether any worker is still running."""
        while True:
            try:
                pid, status = os.waitpid(-1, os.WNOHANG)
            except ChildProcessError:
                break
            if pid == 0:
                break
            if pid not in self.pids:
                continue
            index = self.pids.index(pid)
            self.pids[index] = None
            self._lost(index)
            code = os.waitstatus_to_exitcode(status)
            if code == 0 or self._stopping:
                log.info('Worker %d (pid %d) exited', index, pid)
                continue
            if self._restarts >= self.max_restarts:
                raise RuntimeError('Too many worker restarts, giving up')
            self._restarts += 1
            log.warning('Worker %d (pid %d) exited with %d, restarting', index, pid, code)
            if self._spawn(index):
                # The restarted worker returns from start() through here.
                raise _WorkerStarted(index)
        return any(pid is not None for pid in self.pids)


class _WorkerStarted(BaseException):

    def __init__(self, index: int):
        self.index = index


def start_workers(dispatcher: StickyDispatcher) -> int:
    try:
        return dispatcher.start()
    except _WorkerStarted as e:
        return e.index


class StickyWorker:
    """
    The worker side: receives connections from the dispatcher and
    hands them to the Bokeh server's ``HTTPServer``.
    """

    def __init__(self, index: int, control: socket.socket, port: int | None):
        self.index = index
        self.control = control
        self.port = port
        self._server: Any = None
        self._last_load: int | None = None

    @contextmanager
    def without_binding(self) -> Iterator[None]:
        """
        Keeps Bokeh's ``Server`` from binding the public port, which
        the dispatcher holds.
        """
        import bokeh.server.server as bk_server
        bind_sockets = bk_server.bind_sockets
        bk_server.bind_sockets = lambda address, port: ([], self.port)  # type: ignore
        try:
            yield
        finally:
            bk_server.bind_sockets = bind_sockets

    def attach(self, server: Any, register_session: Callable[[Callable[[Any], None]], None]) -> None:
        from tornado.ioloop import IOLoop, PeriodicCallback

        self._server = server
        tornado_app = server._tornado
        tornado_app.transforms.append(cookie_transform(self.index, server.prefix or '/'))
        self.control.setblocking(False)
        server.io_loop.add_handler(self.control.fileno(), self._on_control, IOLoop.READ)
        register_session(self._on_session_created)
        self._reporter = PeriodicCallback(self._report_load, LOAD_REPORT_INTERVAL)
        self._reporter.start()

    def _send(self, message: str) -> None:
        try:
            self.control.send(message.encode('ascii') + b'\n')
        except (BlockingIOError, InterruptedError):
            pass
        except OSError:
            pass

    def _on_session_created(self, session_context: Any) -> None:
        self._send(f'S{session_context.id}')

    def _report_load(self) -> None:
        load = len(self._server.get_sessions())
        self._send(f'L{load}')

    def _on_control(self, fd: int, events: int) -> None:
        while True:
            try:
                msg, fds, _, _ = socket.recv_fds(self.control, 64, 64)
            except (BlockingIOError, InterruptedError):
                return
            except OSError:
                msg, fds = b'', []
            if not msg and not fds:
                self._server.io_loop.remove_handler(self.control.fileno())
                log.warning('Lost the connection to the dispatcher, shutting down worker %d', self.index)
                os.kill(os.getpid(), signal.SIGTERM)
                return
            for fd in fds:
                self._handle(socket.socket(fileno=fd))

    def _handle(self, conn: socket.socket) -> None:
        from tornado.iostream import IOStream

        http = self._server._http
        try:
            address = conn.getpeername()
        except OSError:
            conn.close()
            return
        conn.setblocking(False)
        stream = IOStream(
            conn, max_buffer_size=http.max_buffer_size, read_chunk_size=http.read_chunk_size
        )
        http.handle_stream(stream, address)


def sticky_supported(kwargs: Mapping[str, Any], io_loop: Any) -> str | None:
    """Returns why sticky routing cannot be used, or None if it can."""
    if sys.platform == 'win32':
        return 'it requires a POSIX platform'
    if io_loop is not None:
        return 'an explicit io_loop was supplied'
    if kwargs.get('ssl_certfile'):
        return 'the dispatcher cannot read the request head of a TLS connection'
    if kwargs.get('unix_socket'):
        return 'it only supports TCP sockets'
    return None
