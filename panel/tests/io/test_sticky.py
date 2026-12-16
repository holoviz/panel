import errno
import selectors
import socket
import sys
import time

from unittest.mock import patch

import pytest

from bokeh.util.token import generate_jwt_token, generate_session_id
from tornado.ioloop import IOLoop

import panel.io.sticky as sticky

from panel.io.server import Server
from panel.io.state import state
from panel.io.sticky import (
    MAX_HEAD_BYTES, StickyDispatcher, StickyWorker, choose_worker,
    parse_request_head, session_id_from_protocols, sticky_supported,
    worker_cookie, worker_index,
)
from panel.tests.util import unix_only


def test_parse_request_head_incomplete():
    assert parse_request_head(b'GET /app HTTP/1.1\r\nHost: localhost\r\n') is None


def test_parse_request_head_cookies():
    head = parse_request_head(
        b'GET /app?x=1 HTTP/1.1\r\nHost: localhost\r\n'
        b'Cookie: a=1; panel_worker=3\r\ncookie: b=2\r\n\r\nbody'
    )
    assert head.cookies == {'a': '1', 'panel_worker': '3', 'b': '2'}
    assert not head.websocket


def test_parse_request_head_websocket():
    head = parse_request_head(
        b'GET /app/ws HTTP/1.1\r\nUpgrade: WebSocket\r\nConnection: Upgrade\r\n'
        b'Sec-WebSocket-Protocol: bokeh, abc.def\r\n\r\n'
    )
    assert head.websocket
    assert head.protocols == ['bokeh', 'abc.def']


def test_parse_request_head_malformed_cookie():
    head = parse_request_head(b'GET / HTTP/1.1\r\nCookie: \x00"bad\r\n\r\n')
    assert head.cookies == {}


def test_session_id_from_protocols():
    session_id = generate_session_id()
    token = generate_jwt_token(session_id)
    assert session_id_from_protocols(['bokeh', token]) == session_id
    assert session_id_from_protocols(['bokeh', 'garbage']) is None
    assert session_id_from_protocols(['other', token]) is None
    assert session_id_from_protocols([]) is None


@pytest.mark.parametrize('decoded', [1, None, '', {'a': 1}, ['x']])
def test_session_id_from_protocols_rejects_non_string_ids(monkeypatch, decoded):
    monkeypatch.setattr('bokeh.util.token.get_session_id', lambda token: decoded)
    assert session_id_from_protocols(['bokeh', 'token']) is None


@pytest.mark.parametrize('value,expected', [
    ('0', 0), ('2', 2), ('3', None), ('01', None), ('-1', None), ('+1', None),
    (' 1', None), ('\u00b2', None), ('\u0661', None), ('99999', None),
    ('9' * 5000, None), ('', None), (None, None), (1, None),
])
def test_worker_index(value, expected):
    assert worker_index(value, 3) == expected


def ws_head(session_id, cookie=None):
    token = generate_jwt_token(session_id)
    lines = [
        'GET /app/ws HTTP/1.1', 'Upgrade: websocket',
        f'Sec-WebSocket-Protocol: bokeh, {token}'
    ]
    if cookie is not None:
        lines.append(f'Cookie: panel_worker={cookie}')
    return parse_request_head(('\r\n'.join(lines) + '\r\n\r\n').encode())


def test_choose_worker_by_cookie():
    head = parse_request_head(b'GET / HTTP/1.1\r\nCookie: panel_worker=2\r\n\r\n')
    assert choose_worker(head, [True] * 3, [0, 0, 9], {}) == 2


@pytest.mark.parametrize('cookie', ['3', '-1', 'x', '', '\u00b2', '01', '9' * 5000])
def test_choose_worker_ignores_invalid_cookie(cookie):
    head = parse_request_head(f'GET / HTTP/1.1\r\nCookie: panel_worker={cookie}\r\n\r\n'.encode('utf-8'))
    assert choose_worker(head, [True] * 3, [5, 1, 9], {}) == 1


def test_choose_worker_skips_dead_cookie_worker():
    head = parse_request_head(b'GET / HTTP/1.1\r\nCookie: panel_worker=0\r\n\r\n')
    assert choose_worker(head, [False, True, True], [0, 4, 3], {}) == 2


def test_choose_worker_least_loaded_round_robin_ties():
    assert choose_worker(None, [True] * 3, [1, 1, 1], {}, start=2) == 2
    assert choose_worker(None, [True] * 3, [1, 0, 0], {}, start=0) == 1


def test_choose_worker_no_worker_alive():
    assert choose_worker(None, [False, False], [0, 0], {}) is None


def test_choose_worker_websocket_session_before_cookie():
    session_id = generate_session_id()
    head = ws_head(session_id, cookie=0)
    assert choose_worker(head, [True] * 2, [0, 0], {session_id: 1}) == 1


def test_choose_worker_websocket_unknown_session_uses_cookie():
    head = ws_head(generate_session_id(), cookie=1)
    assert choose_worker(head, [True] * 2, [0, 5], {}) == 1


def test_choose_worker_websocket_session_on_dead_worker():
    session_id = generate_session_id()
    head = ws_head(session_id)
    assert choose_worker(head, [True, False], [3, 0], {session_id: 1}) == 0


def test_worker_cookie():
    assert worker_cookie(1, '/prefix') == 'panel_worker=1; Path=/prefix; HttpOnly; SameSite=Lax'
    assert worker_cookie(0, '') == 'panel_worker=0; Path=/; HttpOnly; SameSite=Lax'


@pytest.fixture
def dispatcher():
    listener = socket.create_server(('127.0.0.1', 0))
    dispatcher = StickyDispatcher([listener], 2, head_timeout=0.5)
    dispatcher._selector = selectors.DefaultSelector()
    listener.setblocking(False)
    dispatcher._selector.register(listener, selectors.EVENT_READ, ('listen', None))
    workers = []
    for index in range(2):
        parent, child = socket.socketpair()
        parent.setblocking(False)
        dispatcher.controls[index] = parent
        dispatcher.alive[index] = True
        dispatcher._selector.register(parent, selectors.EVENT_READ, ('control', index))
        child.settimeout(2)
        workers.append(child)
    yield dispatcher, listener.getsockname()[1], workers
    for index, worker in enumerate(workers):
        worker.close()
        dispatcher._lost(index)
    listener.close()
    dispatcher._selector.close()


def pump(dispatcher, duration=0.3):
    end = time.monotonic() + duration
    while time.monotonic() < end:
        dispatcher._handle_events(dispatcher._selector.select(0.01))


def receive(worker):
    while True:
        _, fds, _, _ = socket.recv_fds(worker, 1, 1)
        if fds:
            return socket.socket(fileno=fds[0])


def stall(sock):
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_SNDBUF, 4096)
    while True:
        try:
            sock.send(b'x' * 4096)
        except BlockingIOError:
            return


def drain(sock):
    sock.setblocking(False)
    data = b''
    try:
        while chunk := sock.recv(65536):
            data += chunk
    except BlockingIOError:
        pass
    sock.settimeout(2)
    return data


@unix_only
def test_dispatcher_hands_over_unconsumed_connection(dispatcher):
    dispatcher, port, workers = dispatcher
    client = socket.create_connection(('127.0.0.1', port))
    request = b'GET / HTTP/1.1\r\nCookie: panel_worker=1\r\n\r\n'
    client.sendall(request)
    pump(dispatcher)
    conn = receive(workers[1])
    conn.settimeout(2)
    assert conn.recv(1024) == request
    conn.sendall(b'ok')
    assert client.recv(2) == b'ok'
    assert not dispatcher._pending
    client.close()
    conn.close()


@unix_only
def test_dispatcher_keeps_handoffs_until_ack_or_worker_loss(dispatcher, monkeypatch):
    monkeypatch.setattr(sticky, 'MAX_INFLIGHT_HANDOFFS', 2)
    dispatcher, _, workers = dispatcher
    head = parse_request_head(b'GET / HTTP/1.1\r\nCookie: panel_worker=1\r\n\r\n')
    with socket.socket() as first, socket.socket() as second, socket.socket() as third:
        for conn in (first, second, third):
            dispatcher._dispatch(conn, head)
        assert first.fileno() != -1
        assert list(dispatcher._handoffs[1]) == [third]
        assert not dispatcher._selector.select(0)

        with receive(workers[1]):
            workers[1].sendall(b'A\n')
            pump(dispatcher, 0.05)
        assert first.fileno() == -1
        assert second.fileno() != -1
        assert third.fileno() != -1
        assert not dispatcher._handoffs[1]

        workers[1].close()
        pump(dispatcher, 0.05)
        assert second.fileno() == third.fileno() == -1


@unix_only
def test_dispatcher_waits_for_complete_head(dispatcher):
    dispatcher, port, workers = dispatcher
    client = socket.create_connection(('127.0.0.1', port))
    client.sendall(b'GET / HTTP/1.1\r\n')
    pump(dispatcher, 0.1)
    assert len(dispatcher._pending) == 1
    client.sendall(b'Cookie: panel_worker=1\r\n\r\n')
    pump(dispatcher, 0.3)
    assert not dispatcher._pending
    conn = receive(workers[1])
    conn.settimeout(2)
    assert conn.recv(1024).startswith(b'GET / HTTP/1.1\r\nCookie')
    client.close()
    conn.close()


@unix_only
def test_dispatcher_hands_over_slow_head_after_timeout(dispatcher):
    dispatcher, port, workers = dispatcher
    client = socket.create_connection(('127.0.0.1', port))
    client.sendall(b'GET / HTT')
    pump(dispatcher, 0.8)
    assert not dispatcher._pending
    workers[0].setblocking(False)
    workers[1].setblocking(False)
    received = []
    for worker in workers:
        try:
            received.append(receive(worker))
        except BlockingIOError:
            pass
    assert len(received) == 1
    client.close()
    received[0].close()


@unix_only
def test_dispatcher_hands_over_oversized_head(dispatcher):
    dispatcher, port, workers = dispatcher
    client = socket.create_connection(('127.0.0.1', port))
    client.setsockopt(socket.SOL_SOCKET, socket.SO_SNDBUF, MAX_HEAD_BYTES * 4)
    client.sendall(b'GET / HTTP/1.1\r\nX: ' + b'a' * MAX_HEAD_BYTES)
    pump(dispatcher, 0.3)
    assert not dispatcher._pending
    client.close()


@unix_only
def test_dispatcher_closes_connection_closed_before_head(dispatcher):
    dispatcher, port, _ = dispatcher
    client = socket.create_connection(('127.0.0.1', port))
    pump(dispatcher, 0.05)
    client.close()
    pump(dispatcher, 0.1)
    assert not dispatcher._pending


@unix_only
def test_dispatcher_reads_worker_reports(dispatcher):
    dispatcher, _, workers = dispatcher
    workers[1].sendall(b'L7\nSabc\nSde')
    pump(dispatcher, 0.05)
    workers[1].sendall(b'f\n')
    pump(dispatcher, 0.05)
    assert dispatcher.loads == [0, 7]
    assert dict(dispatcher.sessions) == {'abc': 1, 'def': 1}


@unix_only
def test_dispatcher_stops_routing_to_lost_worker(dispatcher):
    dispatcher, port, workers = dispatcher
    workers[1].close()
    pump(dispatcher, 0.05)
    assert dispatcher.alive == [True, False]
    client = socket.create_connection(('127.0.0.1', port))
    client.sendall(b'GET / HTTP/1.1\r\nCookie: panel_worker=1\r\n\r\n')
    pump(dispatcher)
    conn = receive(workers[0])
    client.close()
    conn.close()


@unix_only
@pytest.mark.parametrize('header', ['', 'Cookie: panel_worker=\u00b2', 'Cookie: panel_worker=01'])
def test_dispatcher_routes_invalid_hints_and_keeps_serving(dispatcher, header):
    dispatcher, port, workers = dispatcher
    token = generate_jwt_token(generate_session_id())
    bad = socket.create_connection(('127.0.0.1', port))
    bad.sendall(
        f'GET /ws HTTP/1.1\r\nUpgrade: websocket\r\nSec-WebSocket-Protocol: bokeh, {token}\r\n{header}\r\n\r\n'.encode()
    )
    pump(dispatcher, 0.1)
    good = socket.create_connection(('127.0.0.1', port))
    good.sendall(b'GET / HTTP/1.1\r\nCookie: panel_worker=1\r\n\r\n')
    pump(dispatcher, 0.1)
    assert not dispatcher._pending
    for worker in workers:
        worker.setblocking(False)
    received = drain_fds(workers[0]) + drain_fds(workers[1])
    assert len(received) == 2
    for sock in [bad, good, *received]:
        sock.close()


def drain_fds(worker):
    received = []
    while True:
        try:
            _, fds, _, _ = socket.recv_fds(worker, 4096, 8)
        except BlockingIOError:
            return received
        received.extend(socket.socket(fileno=fd) for fd in fds)


@unix_only
@pytest.mark.parametrize('error', [errno.EMSGSIZE, errno.ENOBUFS])
def test_dispatcher_retries_full_control_socket(dispatcher, error):
    dispatcher, _, workers = dispatcher
    control = dispatcher.controls[0]
    with socket.socket() as conn:
        with patch.object(socket, 'send_fds', side_effect=OSError(error, 'full')):
            dispatcher._dispatch(conn, None)
        assert dispatcher.alive[0]
        assert list(dispatcher._handoffs[0]) == [conn]
        assert dispatcher._selector.get_key(control).events & selectors.EVENT_WRITE

        dispatcher._handle_events(dispatcher._selector.select(0.1))
        assert not dispatcher._handoffs[0]
        assert dispatcher._selector.get_key(control).events == selectors.EVENT_READ
        receive(workers[0]).close()


@unix_only
def test_dispatcher_queues_handoff_to_stalled_worker(dispatcher):
    dispatcher, port, workers = dispatcher
    session_id = generate_session_id()
    dispatcher.sessions[session_id] = 1
    stall(dispatcher.controls[1])
    client = socket.create_connection(('127.0.0.1', port))
    token = generate_jwt_token(session_id)
    client.sendall(
        f'GET /ws HTTP/1.1\r\nUpgrade: websocket\r\nSec-WebSocket-Protocol: bokeh, {token}\r\n\r\n'.encode()
    )
    pump(dispatcher, 0.1)
    assert dispatcher.alive == [True, True]
    assert len(dispatcher._handoffs[1]) == 1
    workers[0].setblocking(False)
    assert drain_fds(workers[0]) == []
    drain(workers[1])
    pump(dispatcher, 0.1)
    assert not dispatcher._handoffs[1]
    conn = receive(workers[1])
    client.close()
    conn.close()


@unix_only
def test_dispatcher_rejects_assigned_connection_when_owner_queue_is_full(dispatcher, monkeypatch):
    dispatcher, port, workers = dispatcher
    monkeypatch.setattr(sticky, 'MAX_QUEUED_HANDOFFS', 2)
    stall(dispatcher.controls[1])
    clients = []
    for _ in range(3):
        client = socket.create_connection(('127.0.0.1', port))
        client.sendall(b'GET / HTTP/1.1\r\nCookie: panel_worker=1\r\n\r\n')
        clients.append(client)
        pump(dispatcher, 0.1)
    assert dispatcher.alive == [True, True]
    assert len(dispatcher._handoffs[1]) == 2
    workers[0].setblocking(False)
    assert drain_fds(workers[0]) == []
    clients[2].settimeout(2)
    try:
        assert clients[2].recv(1) == b''
    except ConnectionResetError:
        pass
    drain(workers[1])
    pump(dispatcher, 0.1)
    retry = socket.create_connection(('127.0.0.1', port))
    retry.sendall(b'GET / HTTP/1.1\r\nCookie: panel_worker=1\r\n\r\n')
    pump(dispatcher, 0.1)
    received = []
    while len(received) < 3:
        received.append(receive(workers[1]))
    assert drain_fds(workers[0]) == []
    for sock in [*clients, retry, *received]:
        sock.close()


@unix_only
def test_dispatcher_requeues_handoffs_of_a_lost_worker(dispatcher):
    dispatcher, port, workers = dispatcher
    stall(dispatcher.controls[1])
    client = socket.create_connection(('127.0.0.1', port))
    client.sendall(b'GET / HTTP/1.1\r\nCookie: panel_worker=1\r\n\r\n')
    pump(dispatcher, 0.1)
    assert len(dispatcher._handoffs[1]) == 1
    workers[1].close()
    pump(dispatcher, 0.1)
    assert dispatcher.alive == [True, False]
    conn = receive(workers[0])
    client.close()
    conn.close()


@unix_only
def test_dispatcher_bounds_accepts_per_turn(dispatcher, monkeypatch):
    monkeypatch.setattr(sticky, 'ACCEPT_BATCH', 2)
    dispatcher, port, workers = dispatcher
    pending = socket.create_connection(('127.0.0.1', port))
    pending.sendall(b'GET / HTTP/1.1\r\n')
    workers[1].sendall(b'L5\n')
    pump(dispatcher, 0.05)
    clients = [socket.create_connection(('127.0.0.1', port)) for _ in range(5)]
    time.sleep(0.05)
    events = dispatcher._selector.select(0.1)
    dispatcher._handle_events(events)
    assert len(dispatcher._pending) == 3
    pending.sendall(b'Cookie: panel_worker=1\r\n\r\n')
    workers[1].sendall(b'L9\n')
    pump(dispatcher, 0.3)
    assert dispatcher.loads[1] >= 9
    conn = receive(workers[1])
    for sock in [pending, conn, *clients]:
        sock.close()


@unix_only
@pytest.mark.parametrize('kwargs,http_server_kwargs,io_loop,reason', [
    ({'ssl_certfile': 'cert.pem'}, None, None, 'TLS'),
    ({}, {'ssl_options': {'certfile': 'cert.pem'}}, None, 'TLS'),
    ({'unix_socket': '/tmp/panel.sock'}, None, None, 'TCP'),
    ({}, None, object(), 'io_loop'),
])
def test_sticky_supported_falls_back(kwargs, http_server_kwargs, io_loop, reason):
    assert reason in sticky_supported(kwargs, io_loop, http_server_kwargs)


@pytest.mark.skipif(sys.platform != 'win32', reason='Windows only')
def test_sticky_supported_requires_posix():
    assert 'POSIX' in sticky_supported({}, None)


@unix_only
def test_sticky_supported_plain_http():
    assert sticky_supported({'port': 0}, None) is None


class FakeLoop:

    READ, WRITE = IOLoop.READ, IOLoop.WRITE

    def __init__(self):
        self.events = {}

    def add_handler(self, fd, handler, events):
        self.events[fd] = events

    def update_handler(self, fd, events):
        self.events[fd] = events

    def remove_handler(self, fd):
        del self.events[fd]


class FakeServer:

    def __init__(self):
        self.io_loop = FakeLoop()
        self.handled = []

    def get_sessions(self):
        return [1, 2]


@pytest.fixture
def worker():
    parent, child = socket.socketpair()
    worker = StickyWorker(0, child, None)
    worker._server = FakeServer()
    worker._attached = True
    child.setblocking(False)
    worker._server.io_loop.add_handler(child.fileno(), None, IOLoop.READ)
    worker.handled = []
    worker._handle = worker.handled.append
    yield worker, parent
    parent.close()
    child.close()


@unix_only
def test_worker_queues_reports_while_dispatcher_is_stalled(worker):
    worker, parent = worker
    fd = worker.control.fileno()
    ids = [f'session-{i:05d}' for i in range(3000)]
    for session_id in ids:
        worker._send(f'S{session_id}')
    assert worker._outbox
    assert worker._server.io_loop.events[fd] == IOLoop.READ | IOLoop.WRITE
    worker._report_load()
    worker._report_load()
    received = b''
    while worker._outbox or worker._load is not None:
        received += drain(parent)
        worker._on_control(fd, IOLoop.WRITE)
    received += drain(parent)
    assert worker._server.io_loop.events[fd] == IOLoop.READ
    lines = received.decode().split('\n')[:-1]
    assert [line[1:] for line in lines if line.startswith('S')] == ids
    assert [line for line in lines if line.startswith('L')] == ['L2']


@unix_only
@pytest.mark.parametrize('error', [errno.EMSGSIZE, errno.ENOBUFS])
def test_worker_retries_full_control_socket(worker, error):
    worker, parent = worker
    fd = worker.control.fileno()
    with patch.object(socket.socket, 'send', side_effect=OSError(error, 'full')):
        worker._send('Sabc')
    assert worker._outbox == b'Sabc\n'
    assert worker._writing
    assert worker._server.io_loop.events[fd] & IOLoop.WRITE

    worker._on_control(fd, IOLoop.WRITE)
    assert drain(parent) == b'Sabc\n'
    assert not worker._writing


@unix_only
def test_worker_acknowledges_handoff_without_descriptor(worker):
    worker, parent = worker
    parent.sendall(b'\0')
    worker._on_control(worker.control.fileno(), IOLoop.READ)
    assert drain(parent) == b'A\n'
    assert not worker.handled


@unix_only
@pytest.mark.parametrize('error', [errno.EMSGSIZE, errno.EMFILE, errno.ENFILE])
def test_worker_acknowledges_dropped_descriptor_once(worker, error):
    worker, parent = worker
    reads = [OSError(error, 'descriptor limit'), (b'\0', [], 0, None), BlockingIOError()]
    with patch.object(socket, 'recv_fds', side_effect=reads), patch.object(sticky.os, 'kill') as kill:
        worker._on_control(worker.control.fileno(), IOLoop.READ)
    kill.assert_not_called()
    assert worker._attached
    assert drain(parent) == b'A\n'
    assert not worker.handled


@unix_only
@pytest.mark.parametrize('error', [None, errno.ECONNRESET, errno.EBADF])
def test_worker_stops_when_dispatcher_is_gone(worker, error):
    worker, parent = worker
    result = OSError(error, 'lost dispatcher') if error else (b'', [], 0, None)
    with patch.object(socket, 'recv_fds', side_effect=[result]), patch.object(sticky.os, 'kill') as kill:
        worker._on_control(worker.control.fileno(), IOLoop.READ)
    kill.assert_called_once()
    assert not worker._attached
    assert not drain(parent)


@unix_only
def test_worker_acknowledges_handoffs_even_with_full_outbox(worker, monkeypatch):
    monkeypatch.setattr(sticky, 'MAX_OUTBOX_BYTES', 1)
    worker, parent = worker
    stall(worker.control)
    worker._send('Sabc')
    with socket.socket() as conn:
        socket.send_fds(parent, [b'\0'], [conn.fileno()])
        worker._on_control(worker.control.fileno(), IOLoop.READ)
    worker.handled[0].close()
    drain(parent)
    worker._on_control(worker.control.fileno(), IOLoop.WRITE)
    assert drain(parent) == b'Sabc\nA\n'


@unix_only
def test_worker_bounds_handoffs_per_turn(worker, monkeypatch):
    monkeypatch.setattr(sticky, 'CONTROL_BATCH', 2)
    worker, parent = worker
    sockets = [socket.socketpair() for _ in range(3)]
    for a, _ in sockets:
        socket.send_fds(parent, [b'\0'], [a.fileno()])
    worker._on_control(worker.control.fileno(), IOLoop.READ)
    assert len(worker.handled) == 2
    worker._on_control(worker.control.fileno(), IOLoop.READ)
    assert len(worker.handled) == 3
    for sock in [*worker.handled, *(s for pair in sockets for s in pair)]:
        sock.close()


@unix_only
@pytest.mark.parametrize('stop', ['stop', 'stop_async'])
def test_server_stop_detaches_sticky_worker(dispatcher, stop, asyncio_loop):
    dispatcher, _, workers = dispatcher
    server = Server({'/': lambda doc: None}, port=0)
    worker = StickyWorker(0, workers[0], None)
    worker.attach(server, state._on_session_created_internal)
    server._sticky_worker = worker
    assert worker._on_session_created in state._on_session_created_internal
    if stop == 'stop':
        server.stop()
    else:
        asyncio_loop.run_until_complete(server.stop_async())
    assert worker._on_session_created not in state._on_session_created_internal
    assert not worker._reporter.is_running()
    assert worker.control.fileno() == -1
    worker.detach()
    pump(dispatcher, 0.05)
    assert dispatcher.alive == [False, True]


@unix_only
def test_worker_interleaved_reports_keep_only_the_latest_load(worker):
    worker, parent = worker
    fd = worker.control.fileno()
    ids = [f'session-{i:05d}' for i in range(3000)]
    for i, session_id in enumerate(ids):
        worker._server.get_sessions = lambda i=i: range(i)
        worker._report_load()
        worker._send(f'S{session_id}')
        assert worker._outbox.count(b'L') <= 1
    worker._server.get_sessions = lambda: range(7)
    worker._report_load()
    received = b''
    while worker._outbox or worker._load is not None:
        received += drain(parent)
        worker._on_control(fd, IOLoop.WRITE)
    received += drain(parent)
    lines = received.decode().split('\n')[:-1]
    assert [line[1:] for line in lines if line.startswith('S')] == ids
    loads = [line for line in lines if line.startswith('L')]
    assert loads[-1] == 'L7'
