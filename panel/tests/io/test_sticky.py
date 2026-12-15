import selectors
import socket
import time

import pytest

from bokeh.util.token import generate_jwt_token, generate_session_id

from panel.io.sticky import (
    MAX_HEAD_BYTES, StickyDispatcher, choose_worker, parse_request_head,
    session_id_from_protocols, sticky_supported, worker_cookie,
)
from panel.tests.util import unix_only


def test_parse_request_head_incomplete():
    assert parse_request_head(b'GET /app HTTP/1.1\r\nHost: localhost\r\n') is None


def test_parse_request_head_cookies():
    head = parse_request_head(
        b'GET /app?x=1 HTTP/1.1\r\nHost: localhost\r\n'
        b'Cookie: a=1; panel_worker=3\r\ncookie: b=2\r\n\r\nbody'
    )
    assert head.method == 'GET'
    assert head.path == '/app?x=1'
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


@pytest.mark.parametrize('cookie', ['3', '-1', 'x', ''])
def test_choose_worker_ignores_invalid_cookie(cookie):
    head = parse_request_head(f'GET / HTTP/1.1\r\nCookie: panel_worker={cookie}\r\n\r\n'.encode())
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
    for sock in [listener, *workers, *dispatcher.controls]:
        if sock is not None:
            sock.close()
    dispatcher._selector.close()


def pump(dispatcher, duration=0.3):
    end = time.monotonic() + duration
    while time.monotonic() < end:
        for key, _ in dispatcher._selector.select(0.01):
            kind, value = key.data
            if kind == 'control':
                dispatcher._read_control(value)
            elif kind == 'listen':
                dispatcher._accept(key.fileobj)
            elif value in dispatcher._pending:
                dispatcher._peek(dispatcher._pending[value])
        dispatcher._check_pending()


def receive(worker):
    _, fds, _, _ = socket.recv_fds(worker, 1, 1)
    return socket.socket(fileno=fds[0])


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


@pytest.mark.parametrize('kwargs,io_loop,reason', [
    ({'ssl_certfile': 'cert.pem'}, None, 'TLS'),
    ({'unix_socket': '/tmp/panel.sock'}, None, 'TCP'),
    ({}, object(), 'io_loop'),
])
def test_sticky_supported_falls_back(kwargs, io_loop, reason):
    assert reason in sticky_supported(kwargs, io_loop)


@unix_only
def test_sticky_supported_plain_http():
    assert sticky_supported({'port': 0}, None) is None
