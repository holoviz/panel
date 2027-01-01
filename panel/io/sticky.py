"""
Sticky routing for ``panel serve --num-procs``.

The parent process keeps the public listening sockets and never serves
requests itself. It peeks at the head of every new connection without
consuming it, picks a worker and hands the connected socket to that
worker over a Unix socketpair (``SCM_RIGHTS``). The worker wraps the
socket in an ``IOStream`` and passes it to its ``HTTPServer`` as if it
had accepted the connection itself, so no bytes are proxied.

A page request and the websocket it opens therefore reach the same
worker. A cookie keeps reloads on that worker while it is responsive.
"""
from __future__ import annotations

import asyncio
import errno
import logging
import os
import re
import selectors
import signal
import socket
import sys
import time

from collections import OrderedDict, deque
from contextlib import contextmanager
from dataclasses import dataclass, field
from types import SimpleNamespace
from typing import TYPE_CHECKING, Any
from urllib.parse import parse_qs, quote, unquote

from bokeh.application.handlers.lifecycle import LifecycleHandler
from tornado.httputil import parse_cookie

from .proxy import (
    forwarded_proto, normalize_root_path, server_path, uses_xheaders,
)

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator, Mapping

    from bokeh.application.application import ServerContext, SessionContext
    from tornado.httputil import HTTPHeaders, HTTPServerRequest

log = logging.getLogger(__name__)

COOKIE_NAME = 'panel_worker'

MAX_HEAD_BYTES = 65536
# A browser that stalls between connecting and sending its request doesn't retry
# a WebSocket, so wait as long as nginx does. MAX_PENDING bounds the idle sockets.
HEAD_TIMEOUT = 60.0
MAX_PENDING = 1024
MAX_SESSIONS = 100_000
MAX_RESTARTS = 100
MAX_QUEUED_HANDOFFS = 256
# recv_fds must have room for every unacknowledged handoff from the dispatcher.
MAX_INFLIGHT_HANDOFFS = 64
MAX_OUTBOX_BYTES = 1 << 20
ACCEPT_BATCH = 128
CONTROL_BATCH = 64
LOAD_REPORT_INTERVAL = 1000
WORKER_TIMEOUT = 10.0
SHUTDOWN_TIMEOUT = 3.0

_WORKER_INDEX = re.compile(r'(?:0|[1-9][0-9]{0,3})')

# Cookie paths must match the browser's encoded request path, including
# Chromium's %7C for a pipe. Keep existing percent escapes intact.
_COOKIE_PATH_SAFE = ''.join(
    chr(c) for c in range(0x21, 0x7F) if chr(c) not in '"#<>?\\^`{|}'
)

# A full Unix socket can report EMSGSIZE or ENOBUFS on BSDs, even for one fd.
_SEND_RETRY = (errno.EAGAIN, errno.EWOULDBLOCK, errno.EINTR, errno.EMSGSIZE, errno.ENOBUFS)

_FIRST_RETRY = 0.005
_MAX_RETRY = 0.2


@dataclass
class RequestHead:

    cookies: dict[str, str] = field(default_factory=dict)
    websocket: bool = False
    protocols: list[str] = field(default_factory=list)
    session_id: str | None = None
    path: bytes = b''


def parse_request_head(data: bytes, *, parse_cookies: bool = True) -> RequestHead | None:
    """
    Parses the request line and headers of a peeked HTTP request.

    Returns None while the head is incomplete.
    """
    end = data.find(b'\r\n\r\n')
    if end < 0:
        return None
    lines = data[:end].decode('latin-1').split('\r\n')
    head = RequestHead()
    request = lines[0].split()
    if len(request) >= 2:
        path, _, search = request[1].partition('?')
        head.path = path.encode('latin-1')
        query = parse_qs(search, keep_blank_values=True) if search else {}
        if 'bokeh-token' in query:
            head.session_id = _token_session_id(query['bokeh-token'][-1])
        elif 'bokeh-session-id' in query:
            head.session_id = query['bokeh-session-id'][-1]
    upgrade = False
    for line in lines[1:]:
        name, sep, value = line.partition(':')
        if not sep:
            continue
        name, value = name.strip().lower(), value.strip()
        if name == 'cookie' and parse_cookies:
            head.cookies.update(_parse_cookies(value))
        elif name == 'bokeh-session-id':
            head.session_id = value
        elif name == 'upgrade':
            upgrade = value.lower() == 'websocket'
        elif name == 'sec-websocket-protocol':
            head.protocols.extend(p.strip() for p in value.split(',') if p.strip())
    head.websocket = upgrade
    if upgrade:
        head.session_id = session_id_from_protocols(head.protocols)
    return head


def _parse_cookies(value: str) -> dict[str, str]:
    cookies = parse_cookie(value)
    cookies.pop('', None)
    return cookies


def session_id_from_protocols(protocols: list[str]) -> str | None:
    """
    Extracts the Bokeh session id from the token a Bokeh client sends
    in the ``Sec-WebSocket-Protocol`` header (``bokeh, <token>``).
    """
    if len(protocols) != 2 or protocols[0] != 'bokeh':
        return None
    return _token_session_id(protocols[1])


def _token_session_id(token: str) -> str | None:
    from bokeh.util.token import get_session_id
    try:
        session_id = get_session_id(token)
    except Exception:
        return None
    # The token payload is client controlled and not validated here.
    if not isinstance(session_id, str) or not session_id:
        return None
    return session_id


def worker_index(value: Any, num_workers: int) -> int | None:
    """Returns the worker a cookie value names, or None if it is not a
    canonical index of an existing worker."""
    if not isinstance(value, str) or not _WORKER_INDEX.fullmatch(value):
        return None
    index = int(value)
    return index if index < num_workers else None


def owner_worker(
    head: RequestHead | None,
    alive: list[bool],
    sessions: Mapping[str, int],
    cookie_name: str = COOKIE_NAME,
) -> int | None:
    """Returns the live worker a request is assigned to by its session or cookie."""
    if head is None:
        return None
    if head.session_id:
        index = sessions.get(head.session_id)
        if index is not None and alive[index]:
            return index
    index = worker_index(head.cookies.get(cookie_name), len(alive))
    if index is not None and alive[index]:
        return index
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

    Known sessions go to the worker holding their Bokeh session,
    then requests go to the worker named by the cookie, and otherwise
    to the least loaded live worker (ties broken round robin from
    ``start``). Returns None when no worker is alive.
    """
    index = owner_worker(head, alive, sessions, cookie_name)
    if index is not None:
        return index
    n = len(alive)
    candidates = [(start + i) % n for i in range(n) if alive[(start + i) % n]]
    if not candidates:
        return None
    return min(candidates, key=lambda i: loads[i])


def _cookie_path(path: str) -> str | None:
    if not path:
        return '/'
    if any(ord(ch) < 0x20 or ord(ch) == 0x7F or ch == ';' for ch in path):
        return None
    return quote(path, safe=_COOKIE_PATH_SAFE)


def worker_cookie(
    index: int, path: str, cookie_name: str = COOKIE_NAME, secure: bool = False
) -> str:
    cookie_path = _cookie_path(path)
    if cookie_path is None:
        raise ValueError(f'Unrepresentable cookie path: {path!r}')
    cookie = f'{cookie_name}={index}; Path={cookie_path}; HttpOnly; SameSite=Lax'
    if secure:
        cookie += '; Secure'
    return cookie


def cookie_transform(
    index: int, path: str = '', cookie_name: str = COOKIE_NAME, application: Any = None
) -> type:
    """
    Returns a tornado output transform that sets the worker cookie on
    responses from requests that did not carry it already.
    """
    from tornado.web import OutputTransform

    value = str(index)
    default_prefix = normalize_root_path(path)

    class WorkerCookieTransform(OutputTransform):

        def __init__(self, request: HTTPServerRequest):
            self._request = request

        def transform_first_chunk(
            self, status_code: int, headers: HTTPHeaders, chunk: bytes, finishing: bool
        ) -> tuple[int, HTTPHeaders, bytes]:
            cookie = self._request.cookies.get(cookie_name)
            if cookie is None or cookie.value != value:
                app = application
                if app is None or not hasattr(app, 'prefix'):
                    app = SimpleNamespace(
                        prefix=default_prefix,
                        use_xheaders=bool(getattr(application, 'use_xheaders', False)),
                    )
                handler: Any = SimpleNamespace(application=app, request=self._request)
                public_path = server_path(handler)
                cookie_path = _cookie_path(public_path)
                if cookie_path is None:
                    log.warning("Skipping worker cookie for unrepresentable path: %r", public_path)
                else:
                    proto = forwarded_proto(self._request.headers) if uses_xheaders(handler) else None
                    secure = (proto or self._request.protocol) == 'https'
                    headers.add('Set-Cookie', worker_cookie(index, cookie_path, cookie_name, secure=secure))
            return status_code, headers, chunk

    return WorkerCookieTransform


@dataclass
class _Handoff:

    sock: socket.socket
    deadline: float


@dataclass
class _Queued(_Handoff):

    pinned: bool


@dataclass
class _Pending(_Handoff):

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
        self._ever_ready = [False] * num_procs
        self._report_deadlines: list[float | None] = [None] * num_procs
        self._handoffs: list[deque[_Queued]] = [deque() for _ in range(num_procs)]
        # macOS can discard unread data if the sender closes before recv_fds.
        self._inflight: list[deque[_Handoff]] = [deque() for _ in range(num_procs)]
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
        self._report_deadlines[index] = None
        self.loads[index] = 0
        self._buffers[index] = b''
        self._handoffs[index] = deque()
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
        for queue in (*self._handoffs, *self._inflight):
            for handoff in queue:
                handoff.sock.close()
            queue.clear()
        signal.signal(signal.SIGINT, signal.default_int_handler)
        signal.signal(signal.SIGTERM, signal.SIG_DFL)
        # tornado has no public setter, but pn.serve(show=True) and user
        # code rely on task_id() to tell the workers apart.
        tornado.process._task_id = index  # type: ignore[assignment]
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
            self._handle_events(events)
            try:
                if not self._reap():
                    return 0
            except RuntimeError as error:
                log.error('%s', error)
                self._shutdown()
                return 1
        self._shutdown()
        return 0

    def _handle_events(self, events: list[tuple[selectors.SelectorKey, int]]) -> None:
        # Session reports are read before new heads so that a
        # websocket opened right after its page finds its session.
        for key, mask in events:
            kind, value = key.data
            if kind == 'control' and mask & selectors.EVENT_READ:
                self._read_control(value)
        self._retry_handoffs()
        for key, mask in events:
            kind, value = key.data
            if kind == 'control':
                if mask & selectors.EVENT_WRITE:
                    self._flush_handoffs(value)
            elif kind == 'listen':
                self._accept(key.fileobj)  # type: ignore[arg-type]
            elif value in self._pending:
                self._peek(self._pending[value])
        self._check_pending()

    def _on_signal(self, signum: int, frame: Any) -> None:
        self._stopping = True

    def _shutdown(self) -> None:
        self._stopping = True
        for pid in self.pids:
            if pid is not None:
                try:
                    os.kill(pid, signal.SIGTERM)
                except ProcessLookupError:
                    pass
        deadline = time.monotonic() + SHUTDOWN_TIMEOUT
        while self._reap() and time.monotonic() < deadline:
            time.sleep(0.05)
        for pid in self.pids:
            if pid is not None:
                try:
                    os.kill(pid, signal.SIGKILL)
                    os.waitpid(pid, 0)
                except (ProcessLookupError, ChildProcessError):
                    pass

    def _accept(self, listener: socket.socket) -> None:
        for _ in range(ACCEPT_BATCH):
            try:
                conn, _ = listener.accept()
            except (BlockingIOError, InterruptedError):
                return
            except OSError as e:
                if e.errno in (errno.ECONNABORTED, errno.EMFILE, errno.ENFILE):
                    return
                raise
            conn.setblocking(False)
            now = time.monotonic()
            pending = _Pending(conn, now + self.head_timeout)
            self._pending[conn.fileno()] = pending
            assert self._selector is not None
            self._selector.register(conn, selectors.EVENT_READ, ('conn', conn.fileno()))
            self._peek(pending)
            if len(self._pending) > MAX_PENDING:
                self._peek(next(iter(self._pending.values())), final=True)

    def _peek(self, pending: _Pending, final: bool = False) -> None:
        try:
            data = pending.sock.recv(MAX_HEAD_BYTES, socket.MSG_PEEK)
        except (BlockingIOError, InterruptedError):
            if not final:
                return
            data = b''
        except OSError:
            data = b''
        try:
            head = parse_request_head(data)
        except Exception:
            log.exception('Could not parse request head')
            self._drop(pending)
            pending.sock.close()
            return
        if head is not None:
            self._drop(pending)
            self._dispatch(pending.sock, head)
            return
        if final or not data or len(data) >= MAX_HEAD_BYTES:
            # Without the whole head we could create a second copy of a live session.
            self._drop(pending)
            pending.sock.close()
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
                self._peek(pending, final=True)
            elif pending.retry_at and pending.retry_at <= now:
                pending.retry_at = 0.0
                assert self._selector is not None
                self._selector.register(pending.sock, selectors.EVENT_READ, ('conn', pending.sock.fileno()))
                self._peek(pending)

    def _responsive(self, index: int, now: float) -> bool:
        deadline = self._report_deadlines[index]
        if deadline is None:
            return True
        inflight = self._inflight[index]
        queued = self._handoffs[index]
        return (
            now < deadline and (not inflight or now < inflight[0].deadline)
            and (not queued or now < queued[0].deadline)
        )

    def _available_workers(self, now: float) -> list[bool]:
        return [alive and self._responsive(i, now) for i, alive in enumerate(self.alive)]

    def _retry_handoffs(self) -> None:
        now = time.monotonic()
        for index, queue in enumerate(self._handoffs):
            if not queue or queue[0].deadline > now:
                continue
            available = self._available_workers(now)
            if available[index] or not any(available):
                continue
            # Only unsent connections without a session can safely change workers.
            for _ in range(len(queue)):
                handoff = queue.popleft()
                if handoff.pinned or handoff.deadline > now:
                    queue.append(handoff)
                else:
                    self._dispatch(handoff.sock, None, available.copy())
            if not queue:
                self._set_writable(index, False)

    def _dispatch(
        self, conn: socket.socket, head: RequestHead | None, available: list[bool] | None = None,
    ) -> None:
        now = time.monotonic()
        if available is None:
            available = self._available_workers(now)
            if not any(available):
                available = self.alive.copy()
        session_id = head.session_id if head else None
        if session_id and session_id in self.sessions:
            # A busy worker still owns its sessions, even when its IOLoop cannot report.
            available[self.sessions[session_id]] = True
        while True:
            try:
                index = choose_worker(
                    head, available, self.loads, self.sessions, self.cookie_name, self._next
                )
            except Exception:
                log.exception('Could not select worker for request')
                conn.close()
                return
            if index is None:
                conn.close()
                return
            queue = self._handoffs[index]
            if len(queue) >= MAX_QUEUED_HANDOFFS:
                if index == owner_worker(head, self.alive, self.sessions, self.cookie_name):
                    conn.close()
                    return
                available[index] = False
                continue
            if not queue and len(self._inflight[index]) < MAX_INFLIGHT_HANDOFFS:
                sent = self._send_handoff(index, conn)
                if sent is None:
                    available[index] = False
                    continue
                if sent:
                    return
                self._set_writable(index, True)
            queue.append(_Queued(conn, now + WORKER_TIMEOUT, bool(session_id)))
            return

    def _send_handoff(self, index: int, conn: socket.socket) -> bool | None:
        """Hands a connection to a worker. Returns False if the worker
        cannot take it yet and None if the worker is gone."""
        control = self.controls[index]
        if control is None:
            return None
        try:
            socket.send_fds(control, [b'\0'], [conn.fileno()])
        except OSError as e:
            if e.errno in _SEND_RETRY:
                return False
            self._lost(index)
            return None
        self._next = (index + 1) % self.num_procs
        self.loads[index] += 1
        self._inflight[index].append(_Handoff(conn, time.monotonic() + WORKER_TIMEOUT))
        return True

    def _flush_handoffs(self, index: int) -> None:
        queue = self._handoffs[index]
        while queue and len(self._inflight[index]) < MAX_INFLIGHT_HANDOFFS:
            if not self._send_handoff(index, queue[0].sock):
                return
            queue.popleft()
        self._set_writable(index, False)

    def _set_writable(self, index: int, writable: bool) -> None:
        control = self.controls[index]
        if control is None:
            return
        events = selectors.EVENT_READ | (selectors.EVENT_WRITE if writable else 0)
        assert self._selector is not None
        self._selector.modify(control, events, ('control', index))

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
            if line == b'A' and self._inflight[index]:
                if len(self._inflight[index]) == MAX_INFLIGHT_HANDOFFS and self._handoffs[index]:
                    self._set_writable(index, True)
                self._inflight[index].popleft().sock.close()
            elif kind == b'L' and payload.isascii() and payload.isdigit():
                self._ever_ready[index] = True
                self._report_deadlines[index] = time.monotonic() + WORKER_TIMEOUT
                self.loads[index] = int(payload)
            elif kind == b'S' and payload:
                session_id = unquote(payload)
                self.sessions[session_id] = index
                self.sessions.move_to_end(session_id)
                if len(self.sessions) > MAX_SESSIONS:
                    self.sessions.popitem(last=False)
            elif kind == b'D' and payload:
                session_id = unquote(payload)
                if self.sessions.get(session_id) == index:
                    del self.sessions[session_id]

    def _lost(self, index: int) -> None:
        self.alive[index] = False
        for session_id in [sid for sid, owner in self.sessions.items() if owner == index]:
            del self.sessions[session_id]
        control = self.controls[index]
        if control is not None:
            assert self._selector is not None
            self._selector.unregister(control)
            control.close()
            self.controls[index] = None
        while self._inflight[index]:
            self._inflight[index].popleft().sock.close()
        queued = list(self._handoffs[index])
        self._handoffs[index].clear()
        for handoff in queued:
            if self._stopping or handoff.deadline <= time.monotonic():
                handoff.sock.close()
            else:
                self._dispatch(handoff.sock, None)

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
            if not self._ever_ready[index]:
                # The worker may have reported readiness after the last select().
                self._read_control(index)
            self._lost(index)
            code = os.waitstatus_to_exitcode(status)
            if code == 0 or self._stopping:
                log.info('Worker %d (pid %d) exited', index, pid)
                continue
            if not self._ever_ready[index]:
                raise RuntimeError(f'Worker {index} exited with {code} during startup')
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


class _SessionReporter(LifecycleHandler):

    def __init__(self, send: Callable[[str], None]):
        super().__init__()
        self._send = send
        self.sessions: dict[str, dict[ServerContext, SessionContext]] = {}

    async def on_session_created(self, session_context):
        session_id = session_context.id
        apps = self.sessions.setdefault(session_id, {})
        if not apps:
            self._send(f'S{quote(session_id)}')
        apps[session_context.server_context] = session_context

        # Bokeh runs this hook in the shielded creation task, before the document is built.
        def creation_done(task):
            if task.cancelled() or task.exception() is not None:
                self._release(session_context)

        task = asyncio.current_task()
        assert task is not None
        task.add_done_callback(creation_done)

    async def on_session_destroyed(self, session_context):
        self._release(session_context)

    def _release(self, session_context: SessionContext) -> None:
        apps = self.sessions.get(session_context.id)
        # A destroy hook may have yielded to a replacement on the same app.
        if not apps or apps.get(session_context.server_context) is not session_context:
            return
        del apps[session_context.server_context]
        if not apps:
            del self.sessions[session_context.id]
            self._send(f'D{quote(session_context.id)}')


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
        self._session_reporter = _SessionReporter(self._send)
        self._reporter: Any = None
        self._outbox = bytearray()
        self._load: int | None = None
        self._writing = False
        self._attached = False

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

    def attach(self, server: Any) -> None:
        from tornado.ioloop import IOLoop, PeriodicCallback

        self._server = server
        tornado_app = server._tornado
        tornado_app.transforms.append(
            cookie_transform(self.index, server.prefix, application=tornado_app)
        )
        self.control.setblocking(False)
        server.io_loop.add_handler(self.control.fileno(), self._on_control, IOLoop.READ)
        for context in tornado_app.applications.values():
            handlers = context.application._handlers
            if self._session_reporter not in handlers:
                # Run before application hooks that may raise or await other work.
                handlers.insert(0, self._session_reporter)
        self._reporter = PeriodicCallback(self._report_load, LOAD_REPORT_INTERVAL)
        self._reporter.start()
        self._attached = True
        self._report_load()

    def detach(self) -> None:
        """Stops reporting and closes the control socket, which tells
        the dispatcher to stop routing to this worker."""
        if not self._attached:
            return
        self._attached = False
        if self._reporter is not None:
            self._reporter.stop()
        for context in self._server._tornado.applications.values():
            handlers = context.application._handlers
            if self._session_reporter in handlers:
                handlers.remove(self._session_reporter)
        self._session_reporter.sessions.clear()
        try:
            self._server.io_loop.remove_handler(self.control.fileno())
        except (KeyError, ValueError):
            pass
        self.control.close()
        self._outbox.clear()

    def _send(self, message: str) -> None:
        if len(self._outbox) >= MAX_OUTBOX_BYTES:
            log.warning('Dispatcher is not reading reports from worker %d, dropping one', self.index)
            return
        self._outbox += message.encode('ascii') + b'\n'
        self._flush()

    def _flush(self) -> None:
        if not self._attached:
            return
        while True:
            # The load only joins the queue once everything before it
            # was written, so a stalled socket never holds stale loads.
            if not self._outbox and self._load is not None:
                self._outbox += f'L{self._load}\n'.encode('ascii')
                self._load = None
            if not self._outbox:
                break
            try:
                sent = self.control.send(self._outbox)
            except OSError as e:
                if e.errno in _SEND_RETRY:
                    break
                # The dispatcher is gone; _on_control sees the EOF.
                self._outbox.clear()
                break
            del self._outbox[:sent]
        self._set_writing(bool(self._outbox))

    def _set_writing(self, writing: bool) -> None:
        from tornado.ioloop import IOLoop

        if writing == self._writing:
            return
        self._writing = writing
        events = IOLoop.READ | (IOLoop.WRITE if writing else 0)
        self._server.io_loop.update_handler(self.control.fileno(), events)

    def _report_load(self) -> None:
        # Only the latest load matters, so a report waiting behind a
        # stalled socket is replaced rather than queued.
        self._load = len(self._server.get_sessions())
        if not self._writing:
            self._flush()

    def _on_control(self, fd: int, events: int) -> None:
        from tornado.ioloop import IOLoop

        if events & IOLoop.WRITE:
            self._flush()
        if not events & IOLoop.READ:
            return
        # Yield to the HTTP handlers between batches; the handler is
        # level triggered and runs again while handoffs are waiting.
        for _ in range(CONTROL_BATCH):
            try:
                msg, fds, _, _ = socket.recv_fds(self.control, MAX_INFLIGHT_HANDOFFS, MAX_INFLIGHT_HANDOFFS)
            except (BlockingIOError, InterruptedError):
                return
            except OSError as e:
                if e.errno in (errno.EMSGSIZE, errno.EMFILE, errno.ENFILE):
                    # macOS leaves the handoff byte queued after dropping the fd.
                    log.warning('Worker %d could not receive a descriptor: %s', self.index, e)
                    continue
                if e.errno not in (errno.ECONNRESET, errno.EBADF):
                    raise
                msg, fds = b'', []
            for fd in fds:
                os.set_inheritable(fd, False)
            if not msg and not fds:
                self._server.io_loop.remove_handler(self.control.fileno())
                self._attached = False
                log.warning('Lost the connection to the dispatcher, shutting down worker %d', self.index)
                os.kill(os.getpid(), signal.SIGTERM)
                return
            # Each byte releases one dispatcher socket, even if the kernel dropped its fd.
            self._outbox += b'A\n' * len(msg)
            self._flush()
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


def sticky_supported(
    kwargs: Mapping[str, Any], io_loop: Any, http_server_kwargs: Mapping[str, Any] | None = None
) -> str | None:
    """Returns why sticky routing cannot be used, or None if it can."""
    if sys.platform == 'win32':
        return 'it requires a POSIX platform'
    if io_loop is not None:
        return 'an explicit io_loop was supplied'
    if kwargs.get('ssl_certfile') or (http_server_kwargs or {}).get('ssl_options') is not None:
        return 'the dispatcher cannot read the request head of a TLS connection'
    if kwargs.get('unix_socket'):
        return 'it only supports TCP sockets'
    return None
