import argparse
import asyncio
import socket
import threading
import time
import weakref

from contextlib import ExitStack
from unittest.mock import Mock

import pytest

from bokeh.application import Application
from bokeh.application.handlers.lifecycle import LifecycleHandler
from bokeh.util.token import generate_jwt_token
from tornado.httpclient import AsyncHTTPClient, HTTPRequest
from tornado.ioloop import IOLoop
from tornado.websocket import websocket_connect

from panel.command.serve import Serve
from panel.io import loops
from panel.io.admin_auth import mark_admin_application
from panel.io.server import Server


@pytest.mark.parametrize(('flags', 'error'), [
    (['--ssl-certfile', 'cert.pem'], 'Terminate TLS'),
    (['--num-procs', '0'], '--num-procs'),
    (['--num-procs', '2'], '--num-procs'),
    (['--unix-socket', 'server.sock'], '--unix-socket'),
    (['--reuse-sessions'], '--reuse-sessions'),
    (['--autoreload'], '--autoreload'),
    (['--dev'], '--dev'),
    (['--server', 'fastapi'], '--server tornado'),
])
def test_cli_refuses_incompatible_options(flags, error):
    parser = argparse.ArgumentParser()
    serve = Serve(parser)
    with pytest.raises(ValueError, match=error):
        serve.invoke(parser.parse_args(['--num-loops', '2', *flags]))


@pytest.mark.parametrize('kwargs', [
    {'num_loops': 0}, {'num_loops': -1}, {'num_loops': 2, 'num_procs': 2},
    {'num_loops': 2, 'http_server_kwargs': {'ssl_options': {'certfile': 'cert.pem'}}},
])
def test_server_refuses_incompatible_options(kwargs):
    with pytest.raises(ValueError, match='--num-loops'):
        Server(Application(), address='127.0.0.1', port=0, **kwargs)


@pytest.fixture
async def server():
    apps = {'/app': Application(), '/manage': mark_admin_application(Application())}
    server = Server(apps, port=0, address='127.0.0.1', num_loops=2, prefix='/prefix')
    try:
        yield server
    finally:
        await server.stop_async()


def test_least_loaded_and_admin_routes(server):
    group = server._loop_group
    first, second = group.workers
    assert group.route(b'/prefix/app', None, 1) is first
    assert group.route(b'/prefix/static/index.js', None, 1) is second
    assert group.route(b'/prefix/app', None, 1) is second
    group.claim('busy', first, '/app')
    assert group.route(b'/prefix/manage/ws', None, 10) is first
    assert group.route(b'/prefix/management', None, 10) is second
    assert group.route(b'/prefix/app', None, 10) is first
    assert group.route(b'/prefix/app', None, 10) is second


@pytest.mark.parametrize('request_head', [
    'GET /app/ws HTTP/1.1\r\nUpgrade: WebSocket\r\nSec-WebSocket-Protocol: bokeh, {token}',
    'GET /app/autoload.js?bokeh-token={token} HTTP/1.1',
    'GET /app?bokeh-session-id=known HTTP/1.1',
    'GET /app HTTP/1.1\r\nBokeh-Session-Id: known',
])
def test_partial_head_reaches_owner_unconsumed(server, request_head, monkeypatch):
    parse_cookies = Mock(return_value={})
    monkeypatch.setattr('panel.io.sticky._parse_cookies', parse_cookies)
    group = server._loop_group
    owner = group.workers[1]
    owner.io_loop = Mock()
    group.claim('known', owner, '/app')
    head = (request_head.format(token=generate_jwt_token('known')) + '\r\nCookie: panel_worker=0\r\n\r\n').encode()
    reader, writer = socket.socketpair()
    with reader, writer:
        writer.sendall(head[:-1])
        assert not group.acceptor.peek(reader, (), 1)
        owner.io_loop.add_callback.assert_not_called()
        writer.sendall(head[-1:])
        assert group.acceptor.peek(reader, (), 2)
        owner.io_loop.add_callback.assert_called_once_with(owner.http._handle_connection, reader, ())
        assert reader.recv(len(head)) == head
        parse_cookies.assert_not_called()


@pytest.mark.parametrize('version', ['1.0', '1.1'])
async def test_http_connection_cannot_cross_session_owners(server, version, monkeypatch):
    server.start()
    client = AsyncHTTPClient()
    url = f'http://127.0.0.1:{server.port}/prefix/app'
    await client.fetch(url)
    await client.fetch(url)
    owners = server._loop_group.owners
    first, second = owners
    assert owners[first] is not owners[second]
    handlers = []
    for sid in (first, second):
        app = owners[sid].app
        handler = Mock(wraps=app.find_handler)
        monkeypatch.setattr(app, 'find_handler', handler)
        handlers.append(handler)

    async def request(*ids):
        reader, writer = await asyncio.open_connection('127.0.0.1', server.port)
        try:
            writer.write(b''.join(
                f'GET /prefix/app?bokeh-session-id={sid} HTTP/{version}\r\n'
                f'Host: 127.0.0.1:{server.port}\r\nConnection: keep-alive\r\n\r\n'.encode()
                for sid in ids
            ))
            await writer.drain()
            response = await asyncio.wait_for(reader.read(), 5)
            assert response.startswith(b'HTTP/1.1 200')
            assert response.count(b'HTTP/1.1 ') == 1
            assert b'Connection: close\r\n' in response
        finally:
            writer.close()
            await writer.wait_closed()

    await request(first, second)
    await request(second)
    for handler, sid in zip(handlers, (first, second)):
        handler.assert_called_once()
        assert handler.call_args.args[0].query == f'bokeh-session-id={sid}'
    assert len(server.get_sessions()) == 2


def test_routing_error_closes_only_failed_connection(server, monkeypatch):
    group = server._loop_group
    route = Mock(side_effect=[RuntimeError('routing failed'), group.workers[0]])
    monkeypatch.setattr(group, 'route', route)
    loop = group.workers[0].io_loop = Mock()
    for failed in (True, False):
        reader, writer = socket.socketpair()
        with reader, writer:
            writer.sendall(b'GET / HTTP/1.1\r\n\r\n')
            assert group.acceptor.peek(reader, (), 1)
            assert (reader.fileno() == -1) is failed
    loop.add_callback.assert_called_once()


def test_finished_worker_does_not_receive_connections(server):
    group = server._loop_group
    primary, worker = group.workers
    worker.io_loop = Mock()
    group.claim('known', worker, '/app')
    worker.finished.set_result(None)
    reader, writer = socket.socketpair()
    with reader, writer:
        writer.sendall(b'GET /?bokeh-session-id=known HTTP/1.1\r\n\r\n')
        assert group.acceptor.peek(reader, (), 1)
        assert reader.fileno() == -1
        worker.io_loop.add_callback.assert_not_called()
    for _ in range(4):
        assert group.route(b'/prefix/app', None, 1) is primary


def test_pending_limit_evicts_oldest_connection(server, monkeypatch):
    acceptor = server._loop_group.acceptor
    monkeypatch.setattr(acceptor, 'max_pending', 1)
    first, second = socket.socketpair()
    with first, second:
        listener = Mock()
        listener.accept.side_effect = [(first, ()), (second, ()), BlockingIOError]
        acceptor.accept(listener)
        assert first.fileno() == -1
        assert list(acceptor.pending) == [second]


def test_only_partial_heads_back_off(server, monkeypatch):
    acceptor = server._loop_group.acceptor
    peek = Mock(wraps=acceptor.peek)
    monkeypatch.setattr(acceptor, 'peek', peek)
    reader, writer = socket.socketpair()
    with reader, writer:
        listener = Mock()
        listener.accept.side_effect = [(reader, ()), BlockingIOError]
        acceptor.accept(listener)
        now = time.monotonic()
        acceptor._check_pending(now)
        acceptor._check_pending(now + 1)
        peek.assert_not_called()
        writer.sendall(b'GET /')
        delay = acceptor._poll(1)
        peek.assert_called_once()
        now = peek.call_args.args[2]
        acceptor._check_pending(now + delay / 2)
        assert peek.call_count == 1
        assert acceptor._check_pending(now + delay) > delay
        assert peek.call_count == 2
        acceptor._check_pending(now + loops.HEAD_TIMEOUT)
        assert reader.fileno() == -1
        assert not acceptor.pending


def test_stalled_client_keeps_its_connection(server):
    acceptor = server._loop_group.acceptor
    reader, writer = socket.socketpair()
    with reader, writer:
        listener = Mock()
        listener.accept.side_effect = [(reader, ()), BlockingIOError]
        acceptor.accept(listener)
        acceptor._check_pending(time.monotonic() + 40)
        assert list(acceptor.pending) == [reader]


async def test_discard_checks_session_liveness(server):
    context = server._tornado.applications['/app']
    session = await context.create_session_if_needed('live')
    await context._discard_session(session, lambda session: False)
    assert server.get_sessions('/app') == [session]
    await context._discard_session(session, lambda session: True)
    assert not server._loop_group.owners
    assert not server.get_sessions()


async def test_session_creation_outlives_request(server, monkeypatch):
    context = server._tornado.applications['/app']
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
    assert server._loop_group.owners['pending'].index == 0
    finish.set()
    assert await context.create_session_if_needed('pending') is server.get_session('/app', 'pending')


async def test_removed_one_shots_release_callbacks(server):
    context = server._tornado.applications['/app']
    session = await context.create_session_if_needed('callbacks')
    doc = session.document
    called = asyncio.Event()
    cancelled = doc.add_timeout_callback(called.set, 60_000)
    ref = weakref.ref(cancelled)
    doc.remove_timeout_callback(cancelled)
    del cancelled
    assert ref() is None

    async def on_tick():
        called.set()

    doc.add_next_tick_callback(on_tick)
    await asyncio.wait_for(called.wait(), 5)


async def test_failed_creation_releases_owner(server, monkeypatch):
    context = server._tornado.applications['/app']

    async def initialize(doc):
        raise ValueError('initialization failed')

    monkeypatch.setattr(context, '_initialize_document_async', initialize)
    with pytest.raises(ValueError, match='initialization failed'):
        await context.create_session_if_needed('failed')
    assert not server._loop_group.owners


def test_starting_worker_honors_stop_without_waiting(server, monkeypatch):
    group = server._loop_group
    worker = group.workers[1]
    stop = group.acceptor.stop

    def stop_during_startup():
        stop()
        worker.thread.start()
        worker.finished.result(timeout=5)

    with monkeypatch.context() as patch:
        patch.setattr(group.acceptor, 'stop', stop_during_startup)
        patch.setattr(worker.app, 'stop', Mock(wraps=worker.app.stop))
        group.stop(wait=False)
        worker.app.stop.assert_called_once_with(wait=False)


async def test_unlisten_during_acceptor_start(server, monkeypatch):
    group = server._loop_group
    acceptor = group.acceptor
    starting = threading.Event()
    start = acceptor.thread.start

    def unlisten():
        starting.set()
        server.unlisten()

    thread = threading.Thread(target=unlisten)

    def start_thread():
        thread.start()
        assert starting.wait(5)
        assert not acceptor.stopped.wait(0.2)
        start()

    monkeypatch.setattr(acceptor.thread, 'start', start_thread)
    group._start_acceptor()
    thread.join(5)
    assert not thread.is_alive()
    assert not acceptor.thread.is_alive()
    assert all(s.fileno() == -1 for s in acceptor.sockets)


@pytest.mark.parametrize('wait', [True, False])
def test_stop_releases_listeners_and_workers(asyncio_loop, wait):
    server = Server(Application(), port=0, address='127.0.0.1', num_loops=2)
    server.start()
    asyncio_loop.run_until_complete(asyncio.sleep(0))
    group = server._loop_group
    server.stop(wait=wait)
    if not wait:
        group.workers[1].thread.join(5)
    assert not group.acceptor.thread.is_alive()
    assert all(s.fileno() == -1 for s in group.acceptor.sockets)
    assert not group.workers[1].thread.is_alive()


async def test_stop_with_live_websockets(caplog):
    server = Server(Application(), port=0, address='127.0.0.1', num_loops=2)
    server.start()
    url = f'http://127.0.0.1:{server.port}/'
    with ExitStack() as cleanup:
        clients = []
        try:
            for _ in range(2):
                await AsyncHTTPClient().fetch(url)
            sessions = server.get_sessions()
            assert len(sessions) == 2
            for session in sessions:
                ws = await websocket_connect(
                    url.replace('http:', 'ws:') + 'ws', subprotocols=['bokeh', generate_jwt_token(session.id)]
                )
                cleanup.callback(ws.close)
                clients.append(ws)
                assert 'ACK' in await ws.read_message()
        finally:
            await server.stop_async()
        worker = server._loop_group.workers[1]
        assert not asyncio.all_tasks(worker.io_loop.asyncio_loop)
        for ws in clients:
            # The rest of the ACK may still be buffered.
            async with asyncio.timeout(5):
                while await ws.read_message() is not None:
                    pass
            assert ws.close_code == 1001
    assert 'Uncaught exception GET /ws' not in caplog.text


async def test_sessions_stay_on_their_loop(port):
    created = {}
    destroyed = {}
    hooks = []

    class Lifecycle(LifecycleHandler):
        def on_server_loaded(self, context):
            hooks.append(('loaded', IOLoop.current()))

        def on_server_unloaded(self, context):
            hooks.append(('unloaded', IOLoop.current()))

        async def on_session_created(self, context):
            created.setdefault(context.id, []).append(IOLoop.current())

        async def on_session_destroyed(self, context):
            destroyed[context.id] = IOLoop.current()

    app = Application(Lifecycle())
    server = Server(app, port=port, address='127.0.0.1', num_loops=3, websocket_nodelay=True)
    server.start()
    url = f'http://127.0.0.1:{server.port}/'
    client = AsyncHTTPClient()
    try:
        responses = await asyncio.gather(*(client.fetch(url) for _ in range(9)))
        assert len(created) == len(server.get_sessions()) == 9
        assert len({loops[0] for loops in created.values()}) == 3
        assert all(response.headers['Connection'] == 'close' for response in responses)
        assert all(w.app.settings['websocket_nodelay'] is True for w in server._loop_group.workers)
        for session in server.get_sessions():
            session_id = session.id
            assert server.get_session('/', session_id) is session
            await client.fetch(url, headers={'Bokeh-Session-Id': session_id})
            request = HTTPRequest(url.replace('http:', 'ws:') + 'ws')
            for _ in range(2):
                ws = await websocket_connect(request, subprotocols=['bokeh', generate_jwt_token(session_id)])
                try:
                    assert 'ACK' in await ws.read_message()
                finally:
                    ws.close()
        assert all(len(loops) == 1 for loops in created.values())
    finally:
        await server.stop_async()
    assert hooks == [('loaded', server.io_loop), ('unloaded', server.io_loop)]
    assert destroyed == {sid: loops[0] for sid, loops in created.items()}
    assert not server._loop_group.owners
    assert not any(w.thread.is_alive() for w in server._loop_group.workers)
