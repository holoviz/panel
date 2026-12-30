import asyncio
import errno
import selectors
import socket
import sys
import time

from email.message import Message
from http.cookiejar import CookieJar
from types import SimpleNamespace
from typing import Any
from unittest.mock import Mock, patch
from urllib.request import Request

import pytest

from bokeh.application import Application
from bokeh.core.types import ID
from bokeh.util.token import generate_jwt_token, generate_session_id
from tornado.httputil import HTTPHeaders, HTTPServerRequest, RequestStartLine
from tornado.ioloop import IOLoop

import panel.io.sticky as sticky

from panel.io.application import Application as PanelApplication
from panel.io.logging import panel_logger
from panel.io.server import Server
from panel.io.state import state
from panel.io.sticky import (
    MAX_HEAD_BYTES, StickyDispatcher, StickyWorker, choose_worker,
    cookie_transform, parse_request_head, session_id_from_protocols,
    sticky_supported, worker_cookie, worker_index,
)
from panel.tests.util import unix_only
from panel.util import edit_readonly


def test_parse_request_head_incomplete():
    assert parse_request_head(b'GET /app HTTP/1.1\r\nHost: localhost\r\n') is None


def test_parse_request_head_cookies():
    head = parse_request_head(
        b'GET /app?x=1 HTTP/1.1\r\nHost: localhost\r\n'
        b'Cookie: a=1; panel_worker=3\r\ncookie: b=2\r\n\r\nbody'
    )
    assert head.path == b'/app'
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


@pytest.mark.parametrize('prefix', [
    '', 'x={"a":1}; ', 'x=a b; ', 'bad[cookie]=1; ', 'x="open; ', 'x=1;; ',
])
def test_choose_worker_by_cookie(prefix):
    head = parse_request_head(f'GET / HTTP/1.1\r\nCookie: {prefix}panel_worker=2\r\n\r\n'.encode())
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


@pytest.mark.parametrize(('query', 'header'), [
    ('?bokeh-session-id=a%2Bb', ''),
    (f'?bokeh-token={generate_jwt_token(ID("a+b"))}', ''),
    ('', 'Bokeh-Session-Id: a+b\r\n'),
], ids=['session-id', 'token', 'header'])
def test_choose_worker_http_session_before_cookie(query, header):
    head = parse_request_head(f'GET /app{query} HTTP/1.1\r\n{header}Cookie: panel_worker=0\r\n\r\n'.encode())
    assert choose_worker(head, [True, True], [0, 1], {'a+b': 1}) == 1


def test_choose_worker_websocket_unknown_session_uses_cookie():
    head = ws_head(generate_session_id(), cookie=1)
    assert choose_worker(head, [True] * 2, [0, 5], {}) == 1


def test_choose_worker_websocket_session_on_dead_worker():
    session_id = generate_session_id()
    head = ws_head(session_id)
    assert choose_worker(head, [True, False], [3, 0], {session_id: 1}) == 0


def _parse_cookie_path(header: str) -> str:
    msg = Message()
    msg['Set-Cookie'] = header
    jar = CookieJar()
    response: Any = SimpleNamespace(info=lambda: msg)
    jar.extract_cookies(response, Request('http://localhost/'))
    cookies = list(jar)
    assert len(cookies) == 1
    return cookies[0].path


def test_worker_cookie():
    assert worker_cookie(1, '/prefix') == 'panel_worker=1; Path=/prefix; HttpOnly; SameSite=Lax'
    assert worker_cookie(0, '') == 'panel_worker=0; Path=/; HttpOnly; SameSite=Lax'
    assert (
        worker_cookie(1, '/proxy/app', secure=True)
        == 'panel_worker=1; Path=/proxy/app; HttpOnly; SameSite=Lax; Secure'
    )
    encoded_non_ascii = worker_cookie(1, '/東京/app')
    assert encoded_non_ascii == 'panel_worker=1; Path=/%E6%9D%B1%E4%BA%AC/app; HttpOnly; SameSite=Lax'
    assert _parse_cookie_path(encoded_non_ascii) == '/%E6%9D%B1%E4%BA%AC/app'
    assert worker_cookie(1, '/%E6%9D%B1%E4%BA%AC/app') == encoded_non_ascii
    assert worker_cookie(1, '/über/app') == 'panel_worker=1; Path=/%C3%BCber/app; HttpOnly; SameSite=Lax'
    assert worker_cookie(1, '/my app/app') == 'panel_worker=1; Path=/my%20app/app; HttpOnly; SameSite=Lax'
    encoded_semicolon = worker_cookie(1, '/proxy%3Bv=1/app')
    assert encoded_semicolon == 'panel_worker=1; Path=/proxy%3Bv=1/app; HttpOnly; SameSite=Lax'
    assert _parse_cookie_path(encoded_semicolon) == '/proxy%3Bv=1/app'
    assert worker_cookie(1, '/team{1}') == 'panel_worker=1; Path=/team%7B1%7D; HttpOnly; SameSite=Lax'
    assert worker_cookie(1, '/team%7B1%7D') == 'panel_worker=1; Path=/team%7B1%7D; HttpOnly; SameSite=Lax'
    assert worker_cookie(1, '/team^1') == 'panel_worker=1; Path=/team%5E1; HttpOnly; SameSite=Lax'
    assert worker_cookie(1, '/team%5E1') == 'panel_worker=1; Path=/team%5E1; HttpOnly; SameSite=Lax'
    assert (
        worker_cookie(1, '/a"b<c>d`e?f#g\\h')
        == 'panel_worker=1; Path=/a%22b%3Cc%3Ed%60e%3Ff%23g%5Ch; HttpOnly; SameSite=Lax'
    )
    assert worker_cookie(1, '/team[1]|v=1') == 'panel_worker=1; Path=/team[1]%7Cv=1; HttpOnly; SameSite=Lax'
    for bad in ('/proxy;v=1/app', '/bad\r\npath', '/bad\tpath', '/bad\x7fpath'):
        with pytest.raises(ValueError, match='Unrepresentable cookie path'):
            worker_cookie(1, bad)


@pytest.mark.parametrize(
    ('prefix', 'configured_root', 'req_root', 'use_xheaders', 'req_headers', 'protocol', 'expected', 'expected_path'),
    [
        ('', '', None, False, {}, 'http', 'panel_worker=1; Path=/; HttpOnly; SameSite=Lax', '/'),
        ('/app', '', None, False, {}, 'http', 'panel_worker=1; Path=/app; HttpOnly; SameSite=Lax', '/app'),
        ('/app', '/proxy/', None, False, {}, 'http', 'panel_worker=1; Path=/proxy/app; HttpOnly; SameSite=Lax', '/proxy/app'),
        ('', '/proxy/', None, False, {}, 'http', 'panel_worker=1; Path=/proxy; HttpOnly; SameSite=Lax', '/proxy'),
        (
            '/app', '/proxy/', None, True,
            {'X-Forwarded-Prefix': '/other'}, 'http',
            'panel_worker=1; Path=/proxy/app; HttpOnly; SameSite=Lax', '/proxy/app',
        ),
        (
            '/app', '/proxy/', '/asgi', True,
            {'X-Forwarded-Prefix': '/other'}, 'http',
            'panel_worker=1; Path=/asgi/app; HttpOnly; SameSite=Lax', '/asgi/app',
        ),
        (
            '/app', '', None, True,
            {'X-Forwarded-Prefix': '/proxy'}, 'http',
            'panel_worker=1; Path=/proxy/app; HttpOnly; SameSite=Lax', '/proxy/app',
        ),
        (
            '/app', '', None, True,
            {'X-Script-Name': '/proxy'}, 'http',
            'panel_worker=1; Path=/proxy/app; HttpOnly; SameSite=Lax', '/proxy/app',
        ),
        (
            '', '', None, True,
            {'X-Forwarded-Prefix': '/proxy', 'X-Forwarded-Proto': 'https'}, 'http',
            'panel_worker=1; Path=/proxy; HttpOnly; SameSite=Lax; Secure', '/proxy',
        ),
        (
            '/app', '', None, True,
            {'X-Forwarded-Prefix': '//evil.com'}, 'http',
            'panel_worker=1; Path=/app; HttpOnly; SameSite=Lax', '/app',
        ),
        (
            '/app', '', None, False,
            {'X-Forwarded-Prefix': '/proxy', 'X-Forwarded-Proto': 'https'}, 'http',
            'panel_worker=1; Path=/app; HttpOnly; SameSite=Lax', '/app',
        ),
        (
            '/app', '', None, False, {}, 'https',
            'panel_worker=1; Path=/app; HttpOnly; SameSite=Lax; Secure', '/app',
        ),
        (
            '/app', '/東京/', None, False, {}, 'http',
            'panel_worker=1; Path=/%E6%9D%B1%E4%BA%AC/app; HttpOnly; SameSite=Lax', '/%E6%9D%B1%E4%BA%AC/app',
        ),
        (
            '/app', '/%E6%9D%B1%E4%BA%AC/', None, False, {}, 'http',
            'panel_worker=1; Path=/%E6%9D%B1%E4%BA%AC/app; HttpOnly; SameSite=Lax', '/%E6%9D%B1%E4%BA%AC/app',
        ),
        (
            '/app', '/team{1}/', None, False, {}, 'http',
            'panel_worker=1; Path=/team%7B1%7D/app; HttpOnly; SameSite=Lax', '/team%7B1%7D/app',
        ),
        (
            '/app', '/team%7B1%7D/', None, False, {}, 'http',
            'panel_worker=1; Path=/team%7B1%7D/app; HttpOnly; SameSite=Lax', '/team%7B1%7D/app',
        ),
        (
            '/app', '/team^1/', None, False, {}, 'http',
            'panel_worker=1; Path=/team%5E1/app; HttpOnly; SameSite=Lax', '/team%5E1/app',
        ),
        (
            '/app', '/team%5E1/', None, False, {}, 'http',
            'panel_worker=1; Path=/team%5E1/app; HttpOnly; SameSite=Lax', '/team%5E1/app',
        ),
        (
            '/app', '', None, True,
            {'X-Forwarded-Prefix': '/proxy%3Bv=1'}, 'http',
            'panel_worker=1; Path=/proxy%3Bv=1/app; HttpOnly; SameSite=Lax', '/proxy%3Bv=1/app',
        ),
        (
            '/app', '', None, True,
            {'X-Forwarded-Prefix': '/proxy;v=1'}, 'http',
            None, None,
        ),
        (
            '/app', '/proxy;v=1/', None, False, {}, 'http',
            None, None,
        ),
        (
            '/app', '/bad\r\npath/', None, False, {}, 'http',
            None, None,
        ),
    ],
    ids=[
        'default',
        'prefix-only',
        'explicit-root-with-prefix',
        'explicit-root-only',
        'explicit-root-wins-over-forwarded',
        'request-root-wins-over-base-url',
        'forwarded-prefix-with-prefix',
        'script-name-with-prefix',
        'forwarded-prefix-and-https',
        'invalid-forwarded-prefix-ignored',
        'untrusted-headers-ignored',
        'direct-https',
        'non-ascii-root-path',
        'pre-encoded-non-ascii-root-path',
        'raw-braces-root-path',
        'pre-encoded-braces-root-path',
        'raw-caret-root-path',
        'pre-encoded-caret-root-path',
        'encoded-semicolon-preserved',
        'semicolon-forwarded-prefix-skipped',
        'semicolon-root-path-skipped',
        'ctl-root-path-skipped',
    ],
)
def test_cookie_transform_public_path_and_secure(
    prefix, configured_root, req_root, use_xheaders, req_headers, protocol, expected, expected_path
):
    """Worker cookie resolves public path (explicit root > trusted forwarded prefix > prefix) and Secure."""
    original_base_url = state._base_url
    try:
        with edit_readonly(state):
            state.base_url = configured_root
        app = SimpleNamespace(prefix=prefix, use_xheaders=use_xheaders)
        transform_cls = cookie_transform(1, prefix, application=app)
        request = HTTPServerRequest(
            start_line=RequestStartLine('GET', '/app', 'HTTP/1.1'),
            headers=HTTPHeaders({'Host': 'localhost', **req_headers}),
        )
        request.protocol = protocol
        if req_root is not None:
            request.root_path = req_root
        headers = HTTPHeaders()
        transform_cls(request).transform_first_chunk(200, headers, b'', True)
        assert headers.get('Set-Cookie') == expected
        if expected_path is not None:
            assert _parse_cookie_path(headers['Set-Cookie']) == expected_path
    finally:
        with edit_readonly(state):
            state.base_url = original_base_url


def test_cookie_transform_default_application():
    """cookie_transform works without an explicit application object."""
    transform_cls = cookie_transform(1, '/app')
    request = HTTPServerRequest(
        start_line=RequestStartLine('GET', '/app', 'HTTP/1.1'),
        headers=HTTPHeaders({'Host': 'localhost'}),
    )
    headers = HTTPHeaders()
    transform_cls(request).transform_first_chunk(200, headers, b'', True)
    assert headers.get('Set-Cookie') == 'panel_worker=1; Path=/app; HttpOnly; SameSite=Lax'


def test_cookie_transform_skips_when_matching_cookie_present():
    """Worker cookie is not re-emitted when the request already carries the worker's index."""
    app = SimpleNamespace(prefix='/app', use_xheaders=True)
    transform_cls = cookie_transform(1, '/app', application=app)
    request = HTTPServerRequest(
        start_line=RequestStartLine('GET', '/app', 'HTTP/1.1'),
        headers=HTTPHeaders({'Host': 'localhost', 'Cookie': 'panel_worker=1', 'X-Forwarded-Prefix': '/proxy'}),
    )
    headers = HTTPHeaders()
    transform_cls(request).transform_first_chunk(200, headers, b'', True)
    assert 'Set-Cookie' not in headers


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
        assert [h.sock for h in dispatcher._handoffs[1]] == [third]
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
@pytest.mark.parametrize('limit', ['pending', 'deadline'])
@pytest.mark.parametrize('complete', [True, False])
def test_dispatcher_never_bypasses_affinity(dispatcher, monkeypatch, limit, complete):
    dispatcher, _, _ = dispatcher
    monkeypatch.setattr(sticky, 'MAX_PENDING', 1)
    dispatcher.sessions['live'] = 1
    idle, idle_conn = socket.socketpair()
    client, conn = socket.socketpair()
    listener = Mock()
    with idle, idle_conn, client, conn:
        if limit == 'pending':
            listener.accept.side_effect = [(idle_conn, None), BlockingIOError()]
            dispatcher._accept(listener)
        listener.accept.side_effect = [(conn, None), BlockingIOError()]
        if limit == 'deadline':
            dispatcher._accept(listener)
        client.sendall(b'GET /ws HTTP/1.1\r\nUpgrade: websocket\r\n')
        if complete:
            token = generate_jwt_token('live')
            client.sendall(f'Sec-WebSocket-Protocol: bokeh, {token}\r\n\r\n'.encode())
        if limit == 'deadline':
            dispatcher._pending[conn.fileno()].deadline = 0
            dispatcher._check_pending()
        else:
            dispatcher._accept(listener)
        assert not dispatcher._inflight[0]
        assert len(dispatcher._inflight[1]) == int(complete)
        if limit == 'pending' and not complete:
            assert idle_conn.fileno() == -1
            assert list(dispatcher._pending) == [conn.fileno()]
            token = generate_jwt_token('live')
            client.sendall(f'Sec-WebSocket-Protocol: bokeh, {token}\r\n\r\n'.encode())
            dispatcher._peek(dispatcher._pending[conn.fileno()])
            assert len(dispatcher._inflight[1]) == 1
        elif not complete:
            assert conn.fileno() == -1


@unix_only
@pytest.mark.parametrize('operation', ['parse_request_head', 'choose_worker'])
def test_dispatcher_isolates_routing_errors(dispatcher, operation, caplog, monkeypatch):
    monkeypatch.setattr(panel_logger, 'propagate', True)
    dispatcher, _, _ = dispatcher
    client, conn = socket.socketpair()
    listener = Mock()
    listener.accept.side_effect = [(conn, None), BlockingIOError()]
    with client, conn, patch.object(sticky, operation, side_effect=ValueError('bad hint')):
        client.sendall(b'GET / HTTP/1.1\r\n\r\n')
        dispatcher._accept(listener)
        assert 'bad hint' in caplog.text
        assert not dispatcher._pending
        assert not any(dispatcher._inflight)
        assert conn.fileno() == -1


@unix_only
def test_dispatcher_rejects_oversized_head(dispatcher):
    dispatcher, port, workers = dispatcher
    client = socket.create_connection(('127.0.0.1', port))
    client.setsockopt(socket.SOL_SOCKET, socket.SO_SNDBUF, MAX_HEAD_BYTES * 4)
    client.sendall(b'GET / HTTP/1.1\r\nX: ' + b'a' * MAX_HEAD_BYTES)
    pump(dispatcher, 0.3)
    assert not dispatcher._pending
    assert not any(dispatcher._inflight)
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
def test_dispatcher_forgets_only_sessions_still_owned_by_worker(dispatcher):
    dispatcher, _, workers = dispatcher
    workers[0].sendall(b'Sfirst\nSsecond\nSthird\n')
    dispatcher._read_control(0)
    workers[1].sendall(b'Sfirst\n')
    dispatcher._read_control(1)
    workers[0].sendall(b'Dfirst\nDsecond\n')
    dispatcher._read_control(0)
    assert dispatcher.sessions == {'first': 1, 'third': 0}
    dispatcher._lost(0)
    assert dispatcher.sessions == {'first': 1}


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
        assert [h.sock for h in dispatcher._handoffs[0]] == [conn]
        assert dispatcher._selector.get_key(control).events & selectors.EVENT_WRITE

        dispatcher._handle_events(dispatcher._selector.select(0.1))
        assert not dispatcher._handoffs[0]
        assert dispatcher._selector.get_key(control).events == selectors.EVENT_READ
        receive(workers[0]).close()


@unix_only
@pytest.mark.parametrize('stall_kind', ['load', 'ack'])
def test_stalled_worker_skipped_until_progress(dispatcher, monkeypatch, stall_kind):
    dispatcher, _, workers = dispatcher
    workers[0].sendall(b'L0\nSlive\n')
    dispatcher._read_control(0)
    clock = Mock()
    clock.monotonic.return_value = time.monotonic()
    monkeypatch.setattr(sticky, 'time', clock)
    monkeypatch.setattr(sticky, 'MAX_INFLIGHT_HANDOFFS', 1)
    client, first = socket.socketpair()
    with client, first, socket.socket() as queued, socket.socket() as fresh, socket.socket() as pinned:
        dispatcher._dispatch(first, ws_head('live'))
        with receive(workers[0]) as received:
            clock.monotonic.return_value += sticky.WORKER_TIMEOUT * 0.75
            dispatcher._dispatch(queued, ws_head('live'))
            clock.monotonic.return_value += sticky.WORKER_TIMEOUT * 0.75
            workers[1].sendall(b'L9\n')
            workers[0].sendall(b'A\n' if stall_kind == 'load' else b'L0\n')
            dispatcher._handle_events(dispatcher._selector.select(1))
            client.sendall(b'x')
            assert received.recv(1) == b'x'
            assert queued.fileno() != -1
            dispatcher._dispatch(fresh, None)
            assert dispatcher._inflight[1][0].sock is fresh
            dispatcher._dispatch(pinned, ws_head('live', cookie=1))
            assert dispatcher._handoffs[0][-1].sock is pinned
            clock.monotonic.return_value += 120
            workers[1].sendall(b'L9\n')
            dispatcher._handle_events(dispatcher._selector.select(1))
            workers[0].sendall(b'A\nL0\n' if stall_kind == 'ack' else b'L0\n')
            dispatcher._read_control(0)
        for conn in (queued, pinned):
            dispatcher._flush_handoffs(0)
            assert dispatcher._inflight[0][0].sock is conn
            receive(workers[0]).close()
            workers[0].sendall(b'A\n')
            dispatcher._read_control(0)
        with socket.socket() as retry:
            dispatcher._dispatch(retry, None)
            assert dispatcher._inflight[0][0].sock is retry


@unix_only
@pytest.mark.parametrize('reported', [True, False])
def test_dispatcher_routes_during_slow_startup(dispatcher, monkeypatch, reported):
    dispatcher, _, workers = dispatcher
    if reported:
        workers[0].sendall(b'L0\n')
        dispatcher._read_control(0)
    clock = Mock()
    clock.monotonic.return_value = time.monotonic() + 120
    monkeypatch.setattr(sticky, 'time', clock)
    workers[1].sendall(b'L9\n')
    dispatcher._read_control(1)
    head = parse_request_head(b'GET / HTTP/1.1\r\nCookie: panel_worker=0\r\n\r\n')
    with socket.socket() as conn:
        dispatcher._dispatch(conn, head)
        expected = 1 if reported else 0
        assert dispatcher._inflight[expected][0].sock is conn


@unix_only
def test_dispatcher_waits_if_all_workers_are_busy(dispatcher, monkeypatch):
    dispatcher, _, workers = dispatcher
    for index, worker in enumerate(workers):
        worker.sendall(b'L0\n')
        dispatcher._read_control(index)
    clock = Mock()
    clock.monotonic.return_value = time.monotonic() + 120
    monkeypatch.setattr(sticky, 'time', clock)
    with socket.socket() as conn:
        dispatcher._dispatch(conn, None)
        assert dispatcher._inflight[0][0].sock is conn


@unix_only
def test_dispatcher_restarts_after_unread_report_and_failed_restart(dispatcher):
    dispatcher, _, workers = dispatcher
    dispatcher.pids[0] = 100
    dispatcher.max_restarts = 2
    workers[0].sendall(b'L0\n')
    with (
        patch.object(sticky.os, 'waitpid', side_effect=[(100, 256), (101, 256), (102, 256)]),
        patch.object(sticky.os, 'fork', side_effect=[101, 102]),
        pytest.raises(RuntimeError, match='Too many worker restarts'),
    ):
        dispatcher._reap()


@unix_only
def test_dispatcher_reassigns_unsent_handoff_despite_load_reports(dispatcher, monkeypatch):
    dispatcher, _, workers = dispatcher
    stall(dispatcher.controls[0])
    with socket.socket() as conn:
        dispatcher._dispatch(conn, None)
        assert dispatcher._handoffs[0]
        clock = Mock()
        clock.monotonic.return_value = time.monotonic() + 120
        monkeypatch.setattr(sticky, 'time', clock)
        workers[0].sendall(b'L0\n')
        workers[1].sendall(b'L9\n')
        dispatcher._handle_events(dispatcher._selector.select(1))
        assert not dispatcher._handoffs[0]
        assert dispatcher._inflight[1][0].sock is conn
        assert dispatcher._selector.get_key(dispatcher.controls[0]).events == selectors.EVENT_READ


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
    with worker.handled[0] as received:
        assert not received.get_inheritable()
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


@pytest.fixture
async def sticky_server(dispatcher):
    dispatcher, _, workers = dispatcher
    worker = StickyWorker(1, workers[1], 0)
    with patch.object(Server, '_start_sticky_workers', return_value=worker):
        server = Server({'/one': Application(), '/two': Application()}, port=0)
    try:
        yield dispatcher, worker, server._tornado.applications
    finally:
        await server.stop_async()


@unix_only
@pytest.mark.parametrize('error', [ValueError, asyncio.CancelledError])
async def test_worker_releases_failed_creation(sticky_server, monkeypatch, error):
    dispatcher, _, apps = sticky_server
    context = apps['/one']

    async def initialize(doc):
        dispatcher._read_control(1)
        assert dispatcher.sessions == {'pending': 1}
        raise error()

    monkeypatch.setattr(context, '_initialize_document_async', initialize)
    with pytest.raises(error):
        await context.create_session_if_needed('pending')
    dispatcher._read_control(1)
    assert not dispatcher.sessions


@unix_only
async def test_worker_keeps_owner_until_last_app_exits(sticky_server):
    dispatcher, worker, apps = sticky_server
    with patch.object(worker._session_reporter, '_send', wraps=worker._send) as send:
        first = await apps['/one'].create_session_if_needed('shared')
        second = await apps['/two'].create_session_if_needed('shared')
        send.assert_called_once_with('Sshared')
    await apps['/one']._discard_session(first, lambda session: True)
    dispatcher._read_control(1)
    assert dispatcher.sessions == {'shared': 1}
    await apps['/two']._discard_session(second, lambda session: True)
    dispatcher._read_control(1)
    assert not dispatcher.sessions


@unix_only
async def test_worker_keeps_replacement_during_destroy(sticky_server, monkeypatch):
    dispatcher, _, apps = sticky_server
    context = apps['/one']
    original = await context.create_session_if_needed('same')
    destroy = context.application.on_session_destroyed

    async def replace(session_context):
        await context.create_session_if_needed('same')
        await destroy(session_context)

    with monkeypatch.context() as patcher:
        patcher.setattr(context.application, 'on_session_destroyed', replace)
        await context._discard_session(original, lambda session: True)
    dispatcher._read_control(1)
    assert dispatcher.sessions == {'same': 1}
    await context._discard_session(context.get_session('same'), lambda session: True)
    dispatcher._read_control(1)
    assert not dispatcher.sessions


@unix_only
async def test_worker_keeps_owner_when_request_is_cancelled(sticky_server, monkeypatch):
    dispatcher, _, apps = sticky_server
    context = apps['/one']
    entered, finish = asyncio.Event(), asyncio.Event()

    async def initialize(doc):
        entered.set()
        await finish.wait()

    monkeypatch.setattr(context, '_initialize_document_async', initialize)
    request = asyncio.create_task(context.create_session_if_needed('pending'))
    await entered.wait()
    request.cancel()
    with pytest.raises(asyncio.CancelledError):
        await request
    finish.set()
    await context.create_session_if_needed('pending')
    dispatcher._read_control(1)
    assert dispatcher.sessions == {'pending': 1}


@unix_only
async def test_worker_detach_during_creation(sticky_server, monkeypatch):
    dispatcher, worker, apps = sticky_server
    context = apps['/one']

    async def initialize(doc):
        dispatcher._read_control(1)
        assert dispatcher.sessions == {'pending': 1}
        worker.detach()
        raise asyncio.CancelledError

    monkeypatch.setattr(context, '_initialize_document_async', initialize)
    with pytest.raises(asyncio.CancelledError):
        await context.create_session_if_needed('pending')
    dispatcher._read_control(1)
    assert not dispatcher.sessions
    assert not worker._outbox


@unix_only
@pytest.mark.parametrize('app_type', [Application, PanelApplication])
async def test_worker_keeps_live_session_during_churn(dispatcher, monkeypatch, app_type):
    monkeypatch.setattr(sticky, 'MAX_SESSIONS', 2)
    dispatcher, _, workers = dispatcher
    worker = StickyWorker(1, workers[1], 0)
    with patch.object(Server, '_start_sticky_workers', return_value=worker):
        server = Server({'/': app_type()}, port=0)
    context = server._tornado.applications['/']
    request = HTTPServerRequest(
        start_line=RequestStartLine('GET', '/', 'HTTP/1.1'), headers=HTTPHeaders({'Host': 'localhost'})
    )
    try:
        await context.create_session_if_needed('live', request)
        dispatcher._read_control(1)
        assert dispatcher.sessions == {'live': 1}
        for session_id in ('one', 'two', 'three'):
            session = await context.create_session_if_needed(session_id, request)
            await context._discard_session(session, lambda session: True)
            dispatcher._read_control(1)
        assert dispatcher.sessions == {'live': 1}
        assert choose_worker(ws_head('live'), dispatcher.alive, [0, 1], dispatcher.sessions) == 1
    finally:
        await server.stop_async()


@unix_only
@pytest.mark.parametrize('stop', ['stop', 'stop_async'])
def test_server_stop_detaches_sticky_worker(dispatcher, stop, asyncio_loop):
    dispatcher, _, workers = dispatcher
    server = Server({'/': lambda doc: None}, port=0)
    worker = StickyWorker(0, workers[0], None)
    app = server._tornado.applications['/'].application
    original = app.handlers
    worker.attach(server)
    server._sticky_worker = worker
    assert app.handlers != original
    if stop == 'stop':
        server.stop()
    else:
        asyncio_loop.run_until_complete(server.stop_async())
    assert app.handlers == original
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
